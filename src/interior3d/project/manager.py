"""프로젝트 관리자: 장부(`project.json`), 작업 기록(`events.jsonl`), 단계 실행, 새 버전 만들기.

`project.json`과 장면 명세 새 버전은 이 모듈만 쓴다 (CLAUDE.md "하지 말 것").
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from filelock import FileLock
from shapely.geometry import Point, Polygon

from interior3d.common.ids import make_id, next_id
from interior3d.common.scene_model import (
    schema_errors,
    validate_semantics,
    write_json_atomic,
)
from interior3d.common.warnings import Notice
from interior3d.project import changes as change_ops
from interior3d.project.catalog import AssetCatalog, canonical_hash
from interior3d.project.design import assets_used, design_summary, used_codes
from interior3d.project.modules import PipelineModules, StageError, UnconnectedModules
from interior3d.project.stages import (
    BY_ID,
    CONFIRMABLE,
    MAX_FAILS,
    STAGE_IDS,
    failed_action,
    index,
    outdated_action,
)

log = logging.getLogger(__name__)

LEDGER_VERSION = "1.1"
SOURCE_EXTS = {".dwg", ".dxf"}
INTERRUPTED_KO = "중간에 멈췄습니다."
VIA = {"parse", "reparse", "consult", "natural_language", "restore", "designer"}
Clock = Callable[[], datetime]


class ProjectError(RuntimeError):
    """프로젝트 관리자 오류. `notice`에 사용자 표시용 경고."""

    def __init__(self, code: str, message_ko: str, ref: str | None = None) -> None:
        super().__init__(message_ko)
        self.notice = Notice(code=code, level="error", message_ko=message_ko, ref=ref)


class LedgerCorrupted(ProjectError):
    """장부 파일을 읽을 수 없음 (PROJ-001)."""


@dataclass
class StageView:
    """화면에 보여 줄 단계 하나."""

    id: str
    name_ko: str
    status: str
    next_action_ko: str
    error_ko: str | None = None
    attempts: int = 0
    checks: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ProjectStatus:
    """`status()` 결과: 단계별 상태와 지금 할 일."""

    project_id: str
    name: str
    current_revision: int
    stages: list[StageView]
    current_stage: str | None
    next_action_ko: str
    notices: list[Notice] = field(default_factory=list)


@dataclass
class RunResult:
    """`run()` 결과."""

    executed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    stopped_at: str | None = None
    stop_status: str | None = None  # needs_human | failed | None(끝까지 감)
    notices: list[Notice] = field(default_factory=list)


@dataclass
class ProjectInfo:
    """`info()` 결과: 파일, 버전별 에셋·설정, 결과물."""

    project_id: str
    name: str
    client: str | None
    current_revision: int
    sources: list[dict[str, Any]]
    revisions: list[dict[str, Any]]
    outputs: list[dict[str, Any]]


def _now() -> datetime:
    return datetime.now().astimezone()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _hash(*parts: Any) -> str:
    return canonical_hash(list(parts))


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("._") or "drawing"


def ledger_problems(p: dict[str, Any]) -> list[str]:
    """장부 일관성 검사 (tests/unit/test_schema_examples.py와 같은 규칙. 버전이 아직 없으면 current_revision 검사 생략)."""
    out = schema_errors(p, "project.schema.json")
    if [s["id"] for s in p.get("stages", [])] != list(STAGE_IDS):
        out.append("단계 순서가 틀립니다.")
    revs = [r["number"] for r in p.get("revisions", [])]
    if revs != sorted(set(revs)):
        out.append("버전 번호가 중복되었거나 순서가 틀립니다.")
    if revs and p.get("current_revision") not in revs:
        out.append("현재 버전이 버전 목록에 없습니다.")
    source_ids = {s["source_id"] for s in p.get("sources", [])}
    for r in p.get("revisions", []):
        if r["source_id"] not in source_ids:
            out.append(f"버전 {r['number']}의 원본 도면 {r['source_id']}가 없습니다.")
        if r.get("parent") is not None and (r["parent"] not in revs or r["parent"] >= r["number"]):
            out.append(f"버전 {r['number']}의 부모 버전이 틀립니다.")
    for o in p.get("outputs", []):
        if o["revision"] not in revs:
            out.append(f"결과물 {o['output_id']}의 버전이 없습니다.")
        if "compare_with" in o and o["compare_with"] not in revs:
            out.append(f"결과물 {o['output_id']}의 비교 버전이 없습니다.")
    ids = [o["output_id"] for o in p.get("outputs", [])]
    if len(ids) != len(set(ids)):
        out.append("결과물 id가 중복되었습니다.")
    return out


class ProjectManager:
    """프로젝트 장부와 단계 실행 (docs/modules/08-project-manager.md)."""

    def __init__(
        self,
        data_dir: Path,
        modules: PipelineModules | None = None,
        library: AssetCatalog | None = None,
        *,
        clock: Clock = _now,
        fit_margin_mm: float = 0.0,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.modules: PipelineModules = modules or UnconnectedModules()
        self.library = library
        self.clock = clock
        self.fit_margin_mm = fit_margin_mm
        self._locks: dict[str, FileLock] = {}
        self._running: set[str] = set()

    # ================================================================ 파일

    def project_dir(self, pid: str) -> Path:
        """프로젝트 폴더."""
        return self.data_dir / "projects" / pid

    def _ledger_path(self, pid: str) -> Path:
        return self.project_dir(pid) / "project.json"

    def _lock(self, pid: str) -> FileLock:
        if pid not in self._locks:
            self.project_dir(pid).mkdir(parents=True, exist_ok=True)
            self._locks[pid] = FileLock(str(self.project_dir(pid) / ".project.lock"))
        return self._locks[pid]

    def _ts(self) -> str:
        return self.clock().isoformat(timespec="milliseconds")

    def _read(self, pid: str) -> dict[str, Any]:
        path = self._ledger_path(pid)
        if not path.is_file():
            raise ProjectError("PROJ-001", f"프로젝트 {pid}를 찾을 수 없습니다.", pid)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise LedgerCorrupted(
                "PROJ-001",
                "프로젝트 장부 파일이 손상되었습니다. 작업 기록(events.jsonl)으로 복구가 필요하니 관리자에게 문의해 주세요.",
                pid,
            ) from e

    def _write(self, pid: str, p: dict[str, Any]) -> None:
        p["updated_at"] = self._ts()
        problems = ledger_problems(p)
        if problems:
            raise ProjectError(
                "PROJ-001", "장부 검사에 실패해 저장하지 않았습니다: " + "; ".join(problems), pid
            )
        write_json_atomic(self._ledger_path(pid), p)

    def _event(
        self,
        pid: str,
        by: str,
        type_: str,
        detail_ko: str,
        *,
        stage: str | None = None,
        revision: int | None = None,
    ) -> None:
        ev: dict[str, Any] = {"at": self._ts(), "by": by, "type": type_}
        if stage is not None:
            ev["stage"] = stage
        if revision is not None:
            ev["revision"] = revision
        ev["detail_ko"] = detail_ko
        path = self.project_dir(pid) / "events.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")

    def _load(self, pid: str) -> dict[str, Any]:
        """장부를 읽고, 중간에 멈춘(`running`) 단계를 `failed`로 바꾼다 (FR-11)."""
        p = self._read(pid)
        if pid in self._running:
            return p
        changed = False
        for st in p["stages"]:
            for cam in (st.get("cameras") or {}).values():
                if cam["status"] == "running":
                    cam["status"] = "failed"
                    cam["error_ko"] = INTERRUPTED_KO
                    changed = True
            if st["status"] == "running":
                st["status"] = "failed"
                st["error_ko"] = INTERRUPTED_KO
                st["next_action_ko"] = failed_action(st["id"], st.get("attempts", 0))
                changed = True
                self._event(
                    pid,
                    "system",
                    "stage_failed",
                    f"[{BY_ID[st['id']].name_ko}] {INTERRUPTED_KO}",
                    stage=st["id"],
                )
        if changed:
            self._write(pid, p)
        return p

    @staticmethod
    def _stage(p: dict[str, Any], sid: str) -> dict[str, Any]:
        return next(s for s in p["stages"] if s["id"] == sid)

    def _scene_path(self, pid: str, number: int) -> Path:
        return self.project_dir(pid) / "scene" / f"rev-{number:04d}.json"

    def _revision(self, p: dict[str, Any], number: int) -> dict[str, Any]:
        for r in p["revisions"]:
            if r["number"] == number:
                return r
        raise ProjectError("PROJ-001", f"버전 {number}이 없습니다.", str(number))

    def load_revision(self, pid: str, number: int | None = None) -> dict[str, Any]:
        """버전의 장면 명세 dict (기본 현재 버전)."""
        p = self._read(pid)
        number = p["current_revision"] if number is None else number
        r = self._revision(p, number)
        return json.loads((self.project_dir(pid) / r["scene_path"]).read_text(encoding="utf-8"))

    def _active_source(self, p: dict[str, Any]) -> dict[str, Any] | None:
        return next((s for s in p["sources"] if s.get("active")), None)

    # ================================================================ 만들기·도면 등록

    def create(
        self, name: str, client: str | None = None, project_id: str | None = None, by: str = "system"
    ) -> str:
        """새 프로젝트를 만들고 id를 돌려준다."""
        if project_id is None:
            stem = self.clock().strftime("p%Y%m%d")
            n = 1
            while self._ledger_path(f"{stem}-{n:02d}").exists():
                n += 1
            project_id = f"{stem}-{n:02d}"
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", project_id):
            raise ProjectError(
                "PROJ-001", f"프로젝트 id는 영문 소문자·숫자·하이픈만 쓸 수 있습니다: {project_id}"
            )
        if self._ledger_path(project_id).exists():
            raise ProjectError("PROJ-001", f"이미 있는 프로젝트입니다: {project_id}", project_id)
        now = self._ts()
        p: dict[str, Any] = {
            "schema_version": LEDGER_VERSION,
            "project_id": project_id,
            "name": name,
        }
        if client:
            p["client"] = client
        p.update(
            {
                "created_at": now,
                "updated_at": now,
                "current_revision": 0,
                "stages": [
                    {
                        "id": s,
                        "status": "pending",
                        "attempts": 0,
                        "next_action_ko": BY_ID[s].todo_ko.format(n=0),
                    }
                    for s in STAGE_IDS
                ],
                "sources": [],
                "revisions": [],
                "outputs": [],
            }
        )
        with self._lock(project_id):
            self._write(project_id, p)
            self._event(project_id, by, "project_created", f"프로젝트 '{name}'를 만들었습니다.")
        return project_id

    def add_source(self, pid: str, file_path: Path, by: str) -> str:
        """원본 도면을 등록한다 (FR-3). 같은 이름도 새 source_id, 옛 파일은 그대로."""
        file_path = Path(file_path)
        if file_path.suffix.lower() not in SOURCE_EXTS:
            raise ProjectError("PROJ-010", f"도면은 DWG 또는 DXF 파일이어야 합니다: {file_path.name}")
        if not file_path.is_file():
            raise ProjectError("PROJ-010", f"도면 파일을 열 수 없습니다: {file_path.name}")
        with self._lock(pid):
            p = self._load(pid)
            sid = next_id("source", [s["source_id"] for s in p["sources"]])
            rel = Path("input") / f"{sid}_{_safe_name(file_path.name)}"
            dest = self.project_dir(pid) / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file_path, dest)
            for s in p["sources"]:
                s["active"] = False
            p["sources"].append(
                {
                    "source_id": sid,
                    "original_name": file_path.name,
                    "stored_path": rel.as_posix(),
                    "sha256": _sha256_file(dest),
                    "uploaded_at": self._ts(),
                    "uploaded_by": by,
                    "active": True,
                }
            )
            self._mark_outdated(p, from_stage="parse")
            self._finish_upload(p)
            self._write(pid, p)
            self._event(pid, by, "source_added", f"도면 '{file_path.name}'을 {sid}로 등록했습니다.")
        return sid

    def _finish_upload(self, p: dict[str, Any]) -> None:
        st = self._stage(p, "upload")
        src = self._active_source(p)
        st.update(
            status="done",
            input_hash=src["sha256"],
            finished_at=self._ts(),
            attempts=st.get("attempts", 0) + 1,
            checks=[{"name": "도면 파일 열림", "passed": True}, {"name": "확장자 dwg/dxf", "passed": True}],
            error_ko=None,
            next_action_ko=BY_ID["upload"].after_ko,
        )

    def _mark_outdated(self, p: dict[str, Any], from_stage: str, keep: tuple[str, ...] = ()) -> None:
        """from_stage부터 뒤 단계 중 이미 진행한 것을 `outdated`로 (FR-9)."""
        for sid in STAGE_IDS[index(from_stage) :]:
            st = self._stage(p, sid)
            if sid in keep or st["status"] in ("pending", "skipped"):
                continue
            st["status"] = "outdated"
            st["error_ko"] = None
            st["next_action_ko"] = outdated_action(sid)
            for cam in (st.get("cameras") or {}).values():
                if cam["status"] != "pending":
                    cam["status"] = "outdated"

    # ================================================================ 상태·기록

    def status(self, pid: str) -> ProjectStatus:
        """단계별 상태와 다음 할 일 (FR-13)."""
        with self._lock(pid):
            p = self._load(pid)
        views = [
            StageView(
                id=st["id"],
                name_ko=BY_ID[st["id"]].name_ko,
                status=st["status"],
                next_action_ko=st.get("next_action_ko") or BY_ID[st["id"]].todo_ko.format(n=0),
                error_ko=st.get("error_ko"),
                attempts=st.get("attempts", 0),
                checks=list(st.get("checks") or []),
            )
            for st in p["stages"]
        ]
        current = next((v for v in views if v.status not in ("done", "skipped")), None)
        notices = []
        for v in views:
            if v.status == "failed" and v.attempts >= MAX_FAILS:
                notices.append(Notice(code="PROJ-011", level="warn", message_ko=v.next_action_ko, ref=v.id))
        if current is None:
            next_action = BY_ID["review_result"].after_ko
        elif current.status in ("needs_human", "failed", "outdated"):
            next_action = current.next_action_ko
        else:
            prev = STAGE_IDS[index(current.id) - 1] if index(current.id) > 0 else None
            prev_view = next((v for v in views if v.id == prev), None)
            next_action = (
                prev_view.next_action_ko
                if prev_view and prev_view.status == "done"
                else current.next_action_ko
            )
        return ProjectStatus(
            project_id=pid,
            name=p["name"],
            current_revision=p["current_revision"],
            stages=views,
            current_stage=current.id if current else None,
            next_action_ko=next_action,
            notices=notices,
        )

    def history(self, pid: str) -> list[dict[str, Any]]:
        """작업 기록 전체 (오래된 것부터)."""
        path = self.project_dir(pid) / "events.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def info(self, pid: str) -> ProjectInfo:
        """파일, 버전별 에셋·설정, 결과물."""
        p = self._read(pid)
        return ProjectInfo(
            project_id=pid,
            name=p["name"],
            client=p.get("client"),
            current_revision=p["current_revision"],
            sources=p["sources"],
            revisions=p["revisions"],
            outputs=p["outputs"],
        )

    # ================================================================ 새 버전

    def _hash_of(self, code: str) -> str | None:
        return self.library.asset_hash(code) if self.library is not None else None

    def _add_revision(
        self,
        pid: str,
        p: dict[str, Any],
        scene: dict[str, Any],
        *,
        parent: int | None,
        by: str,
        via: str,
        source_id: str,
        changes: list[dict[str, Any]],
        label: str | None = None,
        request_text: str | None = None,
    ) -> int:
        number = max((r["number"] for r in p["revisions"]), default=-1) + 1
        rev: dict[str, Any] = {"number": number, "parent": parent}
        if label:
            rev["label"] = label
        rev.update({"created_at": self._ts(), "created_by": by, "changes": changes})
        scene["revision"] = rev
        scene["project"]["id"] = pid
        errors = schema_errors(scene)
        if errors:
            raise ProjectError(
                "PROJ-010", "새 버전이 장면 명세 스키마와 맞지 않습니다: " + "; ".join(errors[:5]), pid
            )
        issues = validate_semantics(scene)
        if issues:
            raise ProjectError(
                "PROJ-010",
                "새 버전 값 검사에 실패했습니다: " + "; ".join(i.message_ko for i in issues[:5]),
                pid,
            )
        path = self._scene_path(pid, number)
        if path.exists():
            raise ProjectError("PROJ-001", f"버전 파일이 이미 있습니다: {path.name}", pid)
        write_json_atomic(path, scene)
        entry: dict[str, Any] = {"number": number, "parent": parent}
        if label:
            entry["label"] = label
        entry.update(
            {
                "scene_path": path.relative_to(self.project_dir(pid)).as_posix(),
                "source_id": source_id,
                "created_at": rev["created_at"],
                "created_by": by,
                "via": via,
            }
        )
        if request_text:
            entry["request_text"] = request_text
        entry["change_count"] = len(changes)
        entry["assets_used"] = assets_used(scene, self._hash_of)
        entry["design"] = design_summary(scene)
        p["revisions"].append(entry)
        p["current_revision"] = number
        return number

    def apply_changes(
        self,
        pid: str,
        base_revision: int,
        changes: list[dict[str, Any]],
        by: str,
        via: str = "consult",
        label: str | None = None,
        request_text: str | None = None,
    ) -> int:
        """상담 변경을 적용해 새 버전을 만들고 번호를 돌려준다 (FR-14~16).

        `changes`는 `[{target, field, to}]` (`finish_overrides`는 `room_id`도). 검사에 걸리면
        `ChangeRejected`(PROJ-020/021)이고 파일은 바뀌지 않는다.
        """
        if via not in VIA - {"parse", "reparse"}:
            raise ValueError(f"via 값이 틀립니다: {via}")
        with self._lock(pid):
            p = self._load(pid)
            base = self._revision(p, base_revision)
            scene = json.loads((self.project_dir(pid) / base["scene_path"]).read_text(encoding="utf-8"))
            new_scene, records = change_ops.apply_changes(scene, changes, self.library, self.fit_margin_mm)
            number = self._add_revision(
                pid,
                p,
                new_scene,
                parent=base_revision,
                by=by,
                via=via,
                source_id=base["source_id"],
                changes=records,
                label=label,
                request_text=request_text,
            )
            self._after_new_revision(p)
            self._write(pid, p)
            detail = ", ".join(r["label_ko"] for r in records)
            self._event(pid, by, "revision_created", f"버전 {number}: {detail}", revision=number)
            return number

    def restore(self, pid: str, revision: int, by: str) -> int:
        """옛 버전 내용으로 새 버전을 만든다 (FR-17). 옛 파일은 그대로."""
        with self._lock(pid):
            p = self._load(pid)
            target = self._revision(p, revision)
            current_no = p["current_revision"]
            current = json.loads(
                (self.project_dir(pid) / self._revision(p, current_no)["scene_path"]).read_text(
                    encoding="utf-8"
                )
            )
            scene = json.loads((self.project_dir(pid) / target["scene_path"]).read_text(encoding="utf-8"))
            records = change_ops.diff_changes(current, scene, self.library)
            if not records:
                raise change_ops.NoChanges(f"현재 버전이 이미 버전 {revision}과 같습니다.")
            number = self._add_revision(
                pid,
                p,
                scene,
                parent=current_no,
                by=by,
                via="restore",
                source_id=target["source_id"],
                changes=records,
                label=f"버전 {revision}으로 되돌림",
            )
            self._after_new_revision(p)
            self._write(pid, p)
            self._event(
                pid,
                by,
                "revision_restored",
                f"버전 {revision}의 내용으로 버전 {number}을 만들었습니다.",
                revision=number,
            )
            return number

    def _after_new_revision(self, p: dict[str, Any]) -> None:
        # 마감·가구만 바뀜 → 시점은 그대로, 에셋 확인과 3D 장면부터 다시 (FR-9)
        self._mark_outdated(p, from_stage="assets", keep=("cameras",))

    # ================================================================ 단계 실행

    def run(
        self, pid: str, from_stage: str | None = None, until: str | None = None, by: str = "system"
    ) -> RunResult:
        """단계를 순서대로 실행한다. 사람 확인 단계나 실패에서 멈춘다 (FR-6~8)."""
        result = RunResult()
        with self._lock(pid):
            p = self._load(pid)
            self._running.add(pid)
            try:
                if from_stage is not None:
                    start = index(from_stage)
                else:
                    start = next(
                        (i for i, s in enumerate(p["stages"]) if s["status"] not in ("done", "skipped")),
                        len(STAGE_IDS),
                    )
                end = index(until) if until else len(STAGE_IDS) - 1
                for sid in STAGE_IDS[start : end + 1]:
                    outcome = self._run_stage(pid, p, sid, force=(sid == from_stage), by=by, result=result)
                    if outcome == "skipped":
                        result.skipped.append(sid)
                        continue
                    result.executed.append(sid)
                    if outcome in ("needs_human", "failed"):
                        result.stopped_at, result.stop_status = sid, outcome
                        break
            finally:
                self._running.discard(pid)
        return result

    def _begin(self, pid: str, p: dict[str, Any], sid: str, h: str, by: str) -> dict[str, Any]:
        st = self._stage(p, sid)
        prev_status = st["status"]
        st["attempts"] = st.get("attempts", 0) + 1 if prev_status == "failed" else 1
        st.update(
            status="running",
            input_hash=h,
            started_at=self._ts(),
            error_ko=None,
            revision=p["current_revision"],
        )
        st.pop("finished_at", None)
        self._write(pid, p)
        self._event(pid, by, "stage_started", f"[{BY_ID[sid].name_ko}] 시작", stage=sid)
        return st

    def _finish(
        self,
        pid: str,
        p: dict[str, Any],
        sid: str,
        checks: list[dict[str, Any]],
        by: str,
        result: RunResult,
        *,
        error_ko: str | None = None,
        after_ko: str | None = None,
    ) -> str:
        st = self._stage(p, sid)
        st["checks"] = checks
        st["finished_at"] = self._ts()
        failed = error_ko is not None or not all(c["passed"] for c in checks)
        if failed:
            if error_ko is None:
                error_ko = "자동 검사 실패: " + ", ".join(
                    f"{c['name']}" + (f" ({c['detail_ko']})" if c.get("detail_ko") else "")
                    for c in checks
                    if not c["passed"]
                )
            st.update(status="failed", error_ko=error_ko, next_action_ko=failed_action(sid, st["attempts"]))
            result.notices.append(Notice(code="PROJ-010", level="error", message_ko=error_ko, ref=sid))
            if st["attempts"] >= MAX_FAILS:
                result.notices.append(
                    Notice(code="PROJ-011", level="warn", message_ko=st["next_action_ko"], ref=sid)
                )
            self._write(pid, p)
            self._event(pid, by, "stage_failed", f"[{BY_ID[sid].name_ko}] 실패: {error_ko}", stage=sid)
            return "failed"
        st.update(status="done", error_ko=None, next_action_ko=after_ko or BY_ID[sid].after_ko.format(n=0))
        self._write(pid, p)
        self._event(pid, by, "stage_done", f"[{BY_ID[sid].name_ko}] 완료", stage=sid)
        return "done"

    def _needs_human(self, pid: str, p: dict[str, Any], sid: str, h: str, action_ko: str, by: str) -> str:
        st = self._stage(p, sid)
        st.update(
            status="needs_human",
            input_hash=h,
            next_action_ko=action_ko,
            error_ko=None,
            revision=p["current_revision"],
        )
        self._write(pid, p)
        self._event(pid, by, "stage_needs_human", f"[{BY_ID[sid].name_ko}] {action_ko}", stage=sid)
        return "needs_human"

    def _current_scene(self, pid: str, p: dict[str, Any]) -> tuple[dict[str, Any], Path]:
        r = self._revision(p, p["current_revision"])
        path = self.project_dir(pid) / r["scene_path"]
        return json.loads(path.read_text(encoding="utf-8")), path

    # ---------------------------------------------------------------- 단계별 입력 해시

    def _stage_hash(self, pid: str, p: dict[str, Any], sid: str) -> str:
        src = self._active_source(p)
        if sid == "upload":
            return src["sha256"] if src else ""
        if sid == "parse":
            return _hash(src["sha256"] if src else None, self.modules.versions.get("parser", ""))
        if not p["revisions"]:
            return _hash(sid, None)
        scene, path = self._current_scene(pid, p)
        root = max(r["number"] for r in p["revisions"] if r["parent"] is None)
        if sid == "review_warnings":
            return _sha256_file(self._scene_path(pid, root))
        codes = sorted({c for c, _, _ in used_codes(scene)})
        asset_hashes = [(c, self._hash_of(c)) for c in codes]
        if sid == "assets":
            unassigned = sorted(f["id"] for f in scene.get("furniture", []) if not f.get("asset_code"))
            return _hash(asset_hashes, unassigned)
        if sid == "cameras":
            return _hash(scene.get("cameras", []))
        assemble = _hash(_sha256_file(path), asset_hashes, self.modules.versions.get("assembler", ""))
        if sid == "assemble":
            return assemble
        if sid == "preview":
            return _hash(assemble, scene.get("cameras", []))
        if sid == "render":
            return _hash(assemble, scene["render"], scene.get("cameras", []))
        if sid == "review_result":
            return _hash(
                [
                    o["output_id"]
                    for o in p["outputs"]
                    if o["kind"] == "render" and o["revision"] == p["current_revision"]
                ]
            )
        raise ValueError(sid)

    # ---------------------------------------------------------------- 단계별 실행

    def _run_stage(
        self, pid: str, p: dict[str, Any], sid: str, *, force: bool, by: str, result: RunResult
    ) -> str:
        st = self._stage(p, sid)
        h = self._stage_hash(pid, p, sid)
        if st["status"] == "done" and st.get("input_hash") == h and not force:
            return "skipped"
        if sid == "upload":
            if self._active_source(p) is None:
                return self._needs_human(pid, p, sid, h, BY_ID["upload"].todo_ko, by)
            self._finish_upload(p)
            self._write(pid, p)
            return "done"
        if sid in ("review_warnings", "review_result"):
            n = len(self._current_scene(pid, p)[0].get("warnings", [])) if p["revisions"] else 0
            return self._needs_human(pid, p, sid, h, BY_ID[sid].todo_ko.format(n=n), by)
        if sid == "cameras":
            checks = self._camera_checks(pid, p)
            if all(c["passed"] for c in checks):
                action = BY_ID["cameras"].todo_ko
            else:
                action = "시점 문제를 고친 뒤 [확인함]을 눌러 주세요: " + ", ".join(
                    c.get("detail_ko", c["name"]) for c in checks if not c["passed"]
                )
            self._stage(p, sid)["checks"] = checks
            return self._needs_human(pid, p, sid, h, action, by)
        if sid == "assets":
            return self._run_assets(pid, p, h, by, result)
        if sid == "render":
            return self._run_render(pid, p, h, by, result)
        handler = {"parse": self._run_parse, "assemble": self._run_assemble, "preview": self._run_preview}[
            sid
        ]
        self._begin(pid, p, sid, h, by)
        try:
            checks, after = handler(pid, p)
        except StageError as e:
            return self._finish(pid, p, sid, [], by, result, error_ko=e.message_ko)
        except Exception as e:  # 모듈의 예상 못 한 오류도 단계 실패로 기록하고 멈춘다
            log.exception("단계 %s 실행 중 오류", sid)
            return self._finish(
                pid, p, sid, [], by, result, error_ko=f"예상하지 못한 오류: {type(e).__name__}: {e}"
            )
        return self._finish(pid, p, sid, checks, by, result, after_ko=after)

    def _run_parse(self, pid: str, p: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
        src = self._active_source(p)
        if src is None:
            raise StageError("올린 도면이 없습니다.")
        previous = self._current_scene(pid, p)[0] if p["revisions"] else None
        kwargs = {"previous": previous} if previous is not None else {}
        scene = self.modules.parse(
            self.project_dir(pid) / src["stored_path"], project_id=pid, project_name=p["name"], **kwargs
        )
        scene.setdefault("project", {"id": pid, "name": p["name"]})
        scene["revision"] = {
            "number": 0,
            "parent": None,
            "created_at": self._ts(),
            "created_by": "plan_parser",
            "changes": [],
        }
        errors = schema_errors(scene)
        issues = [] if errors else validate_semantics(scene)
        checks = [
            {
                "name": "스키마 검사",
                "passed": not errors,
                **({"detail_ko": "; ".join(errors[:3])} if errors else {}),
            },
            {
                "name": "값 검사",
                "passed": not errors and not issues,
                **({"detail_ko": "; ".join(i.message_ko for i in issues[:3])} if issues else {}),
            },
        ]
        if errors or issues:
            return checks, None
        err_warnings = [w for w in scene.get("warnings", []) if w["level"] == "error"]
        checks.append(
            {
                "name": "오류 수준 경고 없음",
                "passed": not err_warnings,
                **({"detail_ko": f"오류 {len(err_warnings)}건"} if err_warnings else {}),
            }
        )
        via = "reparse" if p["revisions"] else "parse"
        self._add_revision(
            pid, p, scene, parent=None, by="plan_parser", via=via, source_id=src["source_id"], changes=[]
        )
        n = len(scene.get("warnings", []))
        if err_warnings:
            raise StageError(
                f"도면에 해결해야 할 오류 {len(err_warnings)}건이 있습니다. 해석 보고서를 보고 도면을 고친 뒤 다시 올려 주세요."
            )
        return checks, BY_ID["parse"].after_ko.format(n=n)

    def _run_assets(self, pid: str, p: dict[str, Any], h: str, by: str, result: RunResult) -> str:
        st = self._begin(pid, p, "assets", h, by)
        scene, _ = self._current_scene(pid, p)
        codes = sorted({c for c, _, _ in used_codes(scene)})
        bad = []
        for code in codes:
            a = self.library.get(code) if self.library is not None else None
            if a is None or a.get("status") != "approved":
                bad.append(code)
        unassigned = [f["id"] for f in scene.get("furniture", []) if not f.get("asset_code")]
        checks = [
            {
                "name": "사용 에셋 모두 승인됨",
                "passed": not bad,
                **(
                    {"detail_ko": f"등록·승인 필요: {', '.join(bad)}"}
                    if bad
                    else {"detail_ko": f"{len(codes)}개"}
                ),
            }
        ]
        if bad:
            return self._finish(
                pid, p, "assets", checks, by, result,
                error_ko=f"에셋 {len(bad)}개 등록이 필요합니다: {', '.join(bad)}",
            )  # fmt: skip
        checks.append(
            {
                "name": "가구 지정",
                "passed": True,
                "detail_ko": f"지정 안 된 가구 {len(unassigned)}개" if unassigned else "모두 지정됨",
            }
        )
        st["checks"] = checks
        if unassigned:
            st["attempts"] = max(0, st["attempts"] - 1)
            return self._needs_human(
                pid,
                p,
                "assets",
                h,
                BY_ID["assets"].todo_ko.format(n=len(unassigned)) + f" ({', '.join(unassigned)})",
                by,
            )
        return self._finish(pid, p, "assets", checks, by, result)

    def _camera_checks(self, pid: str, p: dict[str, Any]) -> list[dict[str, Any]]:
        if not p["revisions"]:
            return [{"name": "시점 1개 이상", "passed": False, "detail_ko": "장면이 아직 없습니다"}]
        scene, _ = self._current_scene(pid, p)
        cams = scene.get("cameras", [])
        checks = [{"name": "시점 1개 이상", "passed": bool(cams), "detail_ko": f"{len(cams)}개"}]
        rooms = [Polygon(r["outline"]) for r in scene.get("rooms", [])]
        walls = [Polygon(w["outline"]) for w in scene.get("walls", [])]
        bad = []
        for c in cams:
            pt = Point(c["position"][0], c["position"][1])
            if any(w.contains(pt) for w in walls):
                bad.append(f"{c['id']} 벽 안")
            elif rooms and not any(r.buffer(1).contains(pt) for r in rooms):
                bad.append(f"{c['id']} 실 밖")
        checks.append(
            {"name": "시점이 실 안", "passed": not bad, **({"detail_ko": ", ".join(bad)} if bad else {})}
        )
        return checks

    def _run_assemble(self, pid: str, p: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
        scene, path = self._current_scene(pid, p)
        number = p["current_revision"]
        out = self.project_dir(pid) / "blend" / f"rev-{number:04d}.blend"
        out.parent.mkdir(parents=True, exist_ok=True)
        res = self.modules.assemble(path, out)
        wanted = [
            o["id"] for g in ("walls", "openings", "rooms", "furniture", "builtins") for o in scene.get(g, [])
        ]
        missing = sorted(set(wanted) - set(res.object_names))
        blend = Path(res.blend_path)
        checks = [
            {"name": ".blend 생성", "passed": blend.is_file()},
            {
                "name": "절대 경로 없음",
                "passed": not res.absolute_paths,
                **({"detail_ko": f"{len(res.absolute_paths)}개"} if res.absolute_paths else {}),
            },
            {
                "name": "객체 id 모두 있음",
                "passed": not missing,
                **({"detail_ko": "없음: " + ", ".join(missing[:10])} if missing else {}),
            },
        ]
        if blend.is_file():
            self._revision(p, number)["blend_path"] = (
                blend.resolve().relative_to(self.project_dir(pid).resolve()).as_posix()
            )
        return checks, None

    def _blend(self, pid: str, p: dict[str, Any]) -> Path:
        r = self._revision(p, p["current_revision"])
        if not r.get("blend_path"):
            raise StageError("3D 장면 파일이 없습니다. [3D 장면 만들기]부터 다시 실행해 주세요.")
        return self.project_dir(pid) / r["blend_path"]

    def _add_output(self, pid: str, p: dict[str, Any], kind: str, path: Path, **extra: Any) -> str:
        oid = make_id("output", len(p["outputs"]) + 1)
        out: dict[str, Any] = {
            "output_id": oid,
            "kind": kind,
            "path": Path(path).resolve().relative_to(self.project_dir(pid).resolve()).as_posix(),
            "revision": p["current_revision"],
        }
        out.update({k: v for k, v in extra.items() if v is not None})
        out["created_at"] = self._ts()
        p["outputs"].append(out)
        return oid

    def _run_preview(self, pid: str, p: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
        scene, _ = self._current_scene(pid, p)
        cams = scene.get("cameras", [])
        out_dir = self.project_dir(pid) / "renders" / f"rev-{p['current_revision']:04d}"
        out_dir.mkdir(parents=True, exist_ok=True)
        images = self.modules.preview(self._blend(pid, p), cams, out_dir)
        checks = []
        for c in cams:
            path = images.get(c["id"])
            ok, detail = _image_ok(path)
            checks.append(
                {"name": f"{c['id']} 미리보기", "passed": ok, **({"detail_ko": detail} if detail else {})}
            )
            if ok:
                self._add_output(pid, p, "preview", path, camera_id=c["id"])
        return checks, None

    def _run_render(self, pid: str, p: dict[str, Any], h: str, by: str, result: RunResult) -> str:
        st = self._begin(pid, p, "render", h, by)
        scene, _ = self._current_scene(pid, p)
        try:
            blend = self._blend(pid, p)
        except StageError as e:
            return self._finish(pid, p, "render", [], by, result, error_ko=e.message_ko)
        render = scene["render"]
        assemble_hash = self._stage_hash(pid, p, "assemble")
        cams_state: dict[str, dict[str, Any]] = st.setdefault("cameras", {})
        for cid in list(cams_state):
            if cid not in {c["id"] for c in scene.get("cameras", [])}:
                del cams_state[cid]
        out_dir = self.project_dir(pid) / "renders" / f"rev-{p['current_revision']:04d}"
        out_dir.mkdir(parents=True, exist_ok=True)
        checks = []
        for cam in scene.get("cameras", []):
            cid = cam["id"]
            ch = _hash(assemble_hash, render, cam)
            state = cams_state.get(cid)
            if state and state["status"] == "done" and state.get("input_hash") == ch:
                checks.append(
                    {
                        "name": f"{cid} 이미지 {render['width']}×{render['height']}",
                        "passed": True,
                        "detail_ko": "이전 결과 사용",
                    }
                )
                continue
            cams_state[cid] = {"status": "running", "input_hash": ch}
            self._write(pid, p)
            try:
                res = self.modules.render(blend, cam, render, out_dir / f"{cid}.png")
                ok, detail = _image_ok(res.path, (render["width"], render["height"]))
            except StageError as e:
                ok, detail, res = False, e.message_ko, None
            except Exception as e:
                log.exception("렌더 %s 오류", cid)
                ok, detail, res = False, f"예상하지 못한 오류: {type(e).__name__}: {e}", None
            name = f"{cid} 이미지 {render['width']}×{render['height']}"
            checks.append({"name": name, "passed": ok, **({"detail_ko": detail} if detail else {})})
            if ok and res is not None:
                oid = self._add_output(
                    pid, p, "render", res.path, camera_id=cid, width=res.width, height=res.height,
                    job_id=res.job_id, cost_usd=res.cost_usd,
                )  # fmt: skip
                cams_state[cid] = {"status": "done", "input_hash": ch, "output_id": oid}
            else:
                cams_state[cid] = {"status": "failed", "input_hash": ch, "error_ko": detail}
        failed = [c for c, s in cams_state.items() if s["status"] != "done"]
        if not scene.get("cameras"):
            checks.append({"name": "시점 1개 이상", "passed": False})
        if failed:
            done = [c for c, s in cams_state.items() if s["status"] == "done"]
            err = f"{', '.join(failed)} 렌더에 실패했습니다."
            outcome = self._finish(pid, p, "render", checks, by, result, error_ko=err)
            if done and st["attempts"] < MAX_FAILS:
                st["next_action_ko"] = (
                    f"잠시 후 [투시도 만들기부터 다시]를 눌러 주세요. {', '.join(done)}은 이미 완료되어 다시 렌더하지 않습니다."
                )
                self._write(pid, p)
            return outcome
        return self._finish(pid, p, "render", checks, by, result)

    # ================================================================ 사람 확인

    def confirm(self, pid: str, stage_id: str, by: str, note: str | None = None) -> None:
        """사람 확인 단계를 완료한다 (FR-8). `assets`는 '지정 안 된 가구는 회색 상자로 둠' 확인."""
        if stage_id not in CONFIRMABLE:
            raise ProjectError(
                "PROJ-010", f"[{BY_ID[stage_id].name_ko}]는 사람이 확인하는 단계가 아닙니다.", stage_id
            )
        with self._lock(pid):
            p = self._load(pid)
            st = self._stage(p, stage_id)
            if st["status"] != "needs_human":
                raise ProjectError(
                    "PROJ-010",
                    f"[{BY_ID[stage_id].name_ko}]는 지금 확인할 차례가 아닙니다. [실행]을 먼저 눌러 주세요.",
                    stage_id,
                )
            checks = list(st.get("checks") or [])
            if stage_id == "cameras":
                checks = self._camera_checks(pid, p)
                if not all(c["passed"] for c in checks):
                    raise ProjectError(
                        "PROJ-010",
                        "시점 검사를 통과하지 못했습니다: "
                        + ", ".join(c.get("detail_ko", c["name"]) for c in checks if not c["passed"]),
                        stage_id,
                    )
            detail = note or ""
            if stage_id == "review_warnings":
                n = len(self._current_scene(pid, p)[0].get("warnings", []))
                detail = f"경고 {n}건 확인함" + (f" ({note})" if note else "")
            elif stage_id == "assets":
                detail = "지정 안 된 가구는 회색 상자로 둠" + (f" ({note})" if note else "")
            checks.append(
                {"name": "디자이너 확인", "passed": True, **({"detail_ko": detail} if detail else {})}
            )
            st.update(
                status="done",
                checks=checks,
                input_hash=self._stage_hash(pid, p, stage_id),
                finished_at=self._ts(),
                error_ko=None,
                next_action_ko=BY_ID[stage_id].after_ko,
            )
            self._write(pid, p)
            self._event(
                pid,
                by,
                "confirmed",
                f"[{BY_ID[stage_id].name_ko}] 확인" + (f": {note}" if note else ""),
                stage=stage_id,
            )


def _image_ok(path: Path | None, size: tuple[int, int] | None = None) -> tuple[bool, str | None]:
    """PNG가 있고, 단색이 아니고, (주면) 크기가 맞는가."""
    if path is None or not Path(path).is_file():
        return False, "이미지를 받지 못함"
    try:
        from PIL import Image

        with Image.open(path) as im:
            if size is not None and im.size != size:
                return False, f"크기 {im.size[0]}×{im.size[1]} (기대 {size[0]}×{size[1]})"
            extrema = im.convert("RGB").getextrema()
            if all(lo == hi for lo, hi in extrema):
                return False, "단색 이미지"
    except OSError as e:
        return False, f"이미지를 열 수 없음: {e}"
    return True, None
