"""`interior3d project ...` 명령."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from interior3d.common.settings import get_settings
from interior3d.project.changes import ChangeRejected, NoChanges
from interior3d.project.manager import ProjectError, ProjectManager
from interior3d.project.stages import CONFIRMABLE, STAGE_IDS

STATUS_KO = {
    "pending": "대기",
    "running": "진행 중",
    "done": "완료",
    "failed": "실패",
    "needs_human": "확인 필요",
    "outdated": "다시 필요",
    "skipped": "건너뜀",
}


def _pm() -> ProjectManager:
    from interior3d.library.defaults import open_library
    from interior3d.project.catalog import LibraryCatalog
    from interior3d.project.modules import ConnectedModules

    settings = get_settings()
    library = open_library(settings)
    return ProjectManager(
        settings.data_dir, modules=ConnectedModules(settings, library), library=LibraryCatalog(library)
    )


def _print_status(pm: ProjectManager, pid: str) -> None:
    s = pm.status(pid)
    print(f"프로젝트 {s.project_id} '{s.name}' (현재 버전 {s.current_revision})")
    for v in s.stages:
        mark = "→" if v.id == s.current_stage else " "
        line = f"{mark} {v.name_ko:<16} {STATUS_KO.get(v.status, v.status)}"
        if v.error_ko:
            line += f"  ({v.error_ko})"
        print(line)
    print(f"다음 할 일: {s.next_action_ko}")
    for n in s.notices:
        print(f"[{n.code}] {n.message_ko}")


def _create(a: argparse.Namespace) -> int:
    pm = _pm()
    pid = pm.create(a.name, client=a.client, project_id=a.id, by=a.by)
    print(pid)
    if a.drawing:
        pm.add_source(pid, Path(a.drawing), by=a.by)
    return 0


def _upload(a: argparse.Namespace) -> int:
    pm = _pm()
    sid = pm.add_source(a.pid, Path(a.drawing), by=a.by)
    print(f"도면을 {sid}로 등록했습니다.")
    return 0


def _status(a: argparse.Namespace) -> int:
    _print_status(_pm(), a.pid)
    return 0


def _run(a: argparse.Namespace) -> int:
    pm = _pm()
    r = pm.run(a.pid, from_stage=a.from_stage, until=a.until, by=a.by)
    for n in r.notices:
        print(f"[{n.code}] {n.message_ko}")
    _print_status(pm, a.pid)
    return 1 if r.stop_status == "failed" else 0


def _confirm(a: argparse.Namespace) -> int:
    pm = _pm()
    pm.confirm(a.pid, a.stage, by=a.by, note=a.note)
    _print_status(pm, a.pid)
    return 0


def _history(a: argparse.Namespace) -> int:
    for ev in _pm().history(a.pid):
        print(f"{ev['at']}  {ev['by']:<10} {ev['detail_ko']}")
    return 0


def _info(a: argparse.Namespace) -> int:
    info = _pm().info(a.pid)
    print(json.dumps(info.__dict__, ensure_ascii=False, indent=2))
    return 0


def _change(a: argparse.Namespace) -> int:
    pm = _pm()
    change = {"target": a.target, "field": a.field, "to": None if a.to == "-" else a.to}
    if a.room:
        change["room_id"] = a.room
    base = a.base if a.base is not None else pm.status(a.pid).current_revision
    n = pm.apply_changes(a.pid, base, [change], by=a.by, via="consult", label=a.label)
    print(f"버전 {n}을 만들었습니다.")
    return 0


def _restore(a: argparse.Namespace) -> int:
    n = _pm().restore(a.pid, a.revision, by=a.by)
    print(f"버전 {a.revision}의 내용으로 버전 {n}을 만들었습니다.")
    return 0


def _guard(func):
    def wrapped(a: argparse.Namespace) -> int:
        try:
            return func(a)
        except ChangeRejected as e:
            for n in e.notices:
                print(f"[{n.code}] {n.message_ko}")
            return 2
        except (ProjectError, NoChanges) as e:
            print(str(e))
            return 2

    return wrapped


def register(sub: argparse._SubParsersAction) -> None:
    """`project` 하위 명령을 붙인다."""
    p = sub.add_parser("project", help="프로젝트 장부·단계 실행 (⑧)")
    ps = p.add_subparsers(dest="project_command", metavar="<작업>", required=True)

    def add(name: str, func, help_ko: str) -> argparse.ArgumentParser:
        sp = ps.add_parser(name, help=help_ko)
        sp.add_argument("--by", default="cli", help="작업한 사람 이름 (기록용)")
        sp.set_defaults(func=_guard(func))
        return sp

    sp = add("create", _create, "새 프로젝트")
    sp.add_argument("name")
    sp.add_argument("--client")
    sp.add_argument("--id", help="프로젝트 id (영문 소문자·숫자·하이픈). 없으면 자동")
    sp.add_argument("--drawing", help="처음 올릴 도면 (DWG/DXF)")
    sp = add("upload", _upload, "도면 올리기 (다시 올리기 포함)")
    sp.add_argument("pid")
    sp.add_argument("drawing")
    for name, func, help_ko in (
        ("status", _status, "단계별 상태와 다음 할 일"),
        ("history", _history, "작업 기록"),
        ("info", _info, "파일·버전·결과물 정보 (JSON)"),
    ):
        add(name, func, help_ko).add_argument("pid")
    sp = add("run", _run, "단계 실행")
    sp.add_argument("pid")
    sp.add_argument("--from", dest="from_stage", choices=STAGE_IDS)
    sp.add_argument("--until", choices=STAGE_IDS)
    sp = add("confirm", _confirm, "사람 확인 단계 완료")
    sp.add_argument("pid")
    sp.add_argument("stage", choices=CONFIRMABLE)
    sp.add_argument("--note")
    sp = add("change", _change, "상담 변경 하나 적용 (새 버전)")
    sp.add_argument("pid")
    sp.add_argument("target", help="객체 id (예: R-001)")
    sp.add_argument("field", help="예: finishes.floor, asset_code, variant")
    sp.add_argument("to", help="새 값 (지우려면 -)")
    sp.add_argument("--room", help="finish_overrides일 때 실 id")
    sp.add_argument("--base", type=int, help="기준 버전 (기본 현재 버전)")
    sp.add_argument("--label")
    sp = add("restore", _restore, "옛 버전 내용으로 새 버전")
    sp.add_argument("pid")
    sp.add_argument("revision", type=int)
