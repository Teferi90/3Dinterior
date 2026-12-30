"""에셋 라이브러리 저장소.

원본은 `<root>/<kind>/<CODE>/asset.json`과 그 옆 파일들이고, `<root>/index.sqlite`는 검색용 사본이다
(지워도 `reindex`로 다시 만든다). 쓰기는 모두 파일 잠금 안에서, 임시 폴더에 만든 뒤 이름을 바꿔 끝낸다.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from filelock import FileLock

from interior3d.common.scene_codes import used_codes
from interior3d.common.scene_model import schema_errors, write_json_atomic
from interior3d.common.settings import Settings, get_settings
from interior3d.common.warnings import Notice

KINDS = ("furniture", "finish", "paint")
STATUS_KO = {"draft": "검수 대기", "approved": "승인", "rejected": "반려", "retired": "폐기"}
#: 허용하는 상태 변화 (FR-3). rejected → draft는 다시 생성할 때
TRANSITIONS = {
    ("draft", "approved"),
    ("draft", "rejected"),
    ("approved", "retired"),
    ("rejected", "draft"),
}
FILE_NAMES = {
    "model": "model.glb",
    "model_lowpoly": "model_lowpoly.glb",
    "raw": "raw/attempt-1.glb",
    "thumbnail": "thumb.png",
    "basecolor": "basecolor.png",
    "normal": "normal.png",
    "roughness": "roughness.png",
}
#: 렌더 결과에 영향을 주는 파일 (해시·클라우드 업로드 대상)
RENDER_FILES = ("model", "basecolor", "normal", "roughness")
PLACEHOLDER_CODE = "BOX-GRAY"
_CODE = re.compile(r"^[A-Z][A-Z0-9]*-[A-Z0-9]+(-[A-Z0-9]+)*$")
_INDEX_VERSION = 1


class LibraryError(RuntimeError):
    """라이브러리 오류. `message_ko`는 사용자에게 보인다."""

    def __init__(self, message_ko: str) -> None:
        super().__init__(message_ko)
        self.message_ko = message_ko


class AssetNotFound(LibraryError):
    """코드가 라이브러리에 없음."""


class AssetExists(LibraryError):
    """같은 코드가 이미 있음."""


class AssetInvalid(LibraryError):
    """스키마 위반 또는 파일 누락."""


class StatusError(LibraryError):
    """허용하지 않는 상태 변화."""


@dataclass(frozen=True)
class Asset:
    """에셋 하나: asset.json 내용과 폴더."""

    data: dict[str, Any]
    folder: Path

    @property
    def code(self) -> str:
        """코드명."""
        return self.data["code"]

    @property
    def kind(self) -> str:
        """furniture | finish | paint."""
        return self.data["kind"]

    @property
    def name_ko(self) -> str:
        """화면 표시 이름."""
        return self.data["name_ko"]

    @property
    def category(self) -> str | None:
        """분류."""
        return self.data.get("category")

    @property
    def status(self) -> str:
        """draft | approved | rejected | retired."""
        return self.data["status"]

    @property
    def size_mm(self) -> tuple[float, float, float] | None:
        """가구 치수 (가로, 깊이, 높이)."""
        d = self.data.get("dimensions")
        return (d["width"], d["depth"], d["height"]) if d else None

    def file(self, role: str) -> Path | None:
        """역할(`model`, `thumbnail`…)의 절대 경로. 없으면 None."""
        rel = self.data.get("files", {}).get(role)
        return self.folder / rel if isinstance(rel, str) else None

    @property
    def sources(self) -> list[Path]:
        """원본 사진 경로."""
        return [self.folder / p for p in self.data.get("files", {}).get("sources", [])]


@dataclass(frozen=True)
class Resolved:
    """`resolve` 결과: ④가 배치·재질에 쓰는 값."""

    code: str
    kind: str
    category: str | None
    name_ko: str
    status: str
    is_approved: bool
    files: dict[str, Path]
    size_mm: tuple[float, float, float] | None = None
    variant: str | None = None
    color_hex: str | None = None
    material_slot: str | None = None
    is_default_variant: bool = True
    finish: dict[str, Any] | None = None
    paint: dict[str, Any] | None = None
    notices: list[Notice] = field(default_factory=list)


@dataclass(frozen=True)
class Problem:
    """`verify`가 찾은 문제."""

    code: str
    kind: str  # missing_file | schema | index | folder
    message_ko: str


def _now() -> datetime:
    return datetime.now().astimezone()


def _safe_rel(rel: str) -> PurePosixPath:
    """폴더 밖으로 나가지 않는 상대 경로인지 확인한다."""
    p = PurePosixPath(rel.replace("\\", "/"))
    if not p.parts or p.is_absolute() or ".." in p.parts or ":" in rel:
        raise AssetInvalid(f"에셋 파일 경로가 올바르지 않습니다: {rel}")
    return p


def _referenced(asset: Mapping[str, Any]) -> list[str]:
    files = asset.get("files", {})
    return [v for k, v in files.items() if k != "sources"] + list(files.get("sources", []))


class Library:
    """코드명으로 에셋을 저장·검색한다."""

    def __init__(
        self,
        root: Path,
        settings: Settings | None = None,
        *,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self.root = Path(root)
        conf = (settings or get_settings()).as_dict().get("library", {})
        self._prefix: dict[str, dict[str, str]] = {
            "furniture": dict(conf.get("furniture_prefix", {})),
            "finish": dict(conf.get("finish_prefix", {})),
        }
        self._paint_prefix = conf.get("paint_prefix", "PT")
        self.category_ko: dict[str, str] = dict(conf.get("category_ko", {}))
        self._alias: dict[str, str] = dict(conf.get("label_alias", {}))
        self.clock = clock
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = FileLock(str(self.root / ".library.lock"))
        self._hash_cache: dict[tuple[str, int, int], str] = {}
        if not self._index_path.is_file():
            self.reindex()

    @classmethod
    def from_settings(cls, settings: Settings) -> Library:
        """`<data_dir>/library`를 연다."""
        return cls(settings.data_dir / "library", settings)

    # ================================================================ 색인

    @property
    def _index_path(self) -> Path:
        return self.root / "index.sqlite"

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._index_path, timeout=30)) as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS assets (code TEXT PRIMARY KEY, kind TEXT, category TEXT, "
                "status TEXT, text TEXT, json TEXT)"
            )
            con.execute("CREATE INDEX IF NOT EXISTS ix_assets ON assets (status, kind, category)")
            con.execute("CREATE TABLE IF NOT EXISTS reserved (code TEXT PRIMARY KEY)")
            con.execute(f"PRAGMA user_version = {_INDEX_VERSION}")
            with con:
                yield con

    @staticmethod
    def _index_row(a: Mapping[str, Any]) -> tuple[str, ...]:
        words = [a["code"], a["name_ko"], a.get("maker", ""), a.get("model_name", ""), *a.get("tags", [])]
        return (
            a["code"],
            a["kind"],
            a.get("category", ""),
            a["status"],
            " ".join(words).casefold(),
            json.dumps(a, ensure_ascii=False, sort_keys=True),
        )

    def _index_put(self, a: Mapping[str, Any]) -> None:
        with self._db() as con:
            con.execute("INSERT OR REPLACE INTO assets VALUES (?,?,?,?,?,?)", self._index_row(a))
            con.execute("DELETE FROM reserved WHERE code = ?", (a["code"],))

    def _folders(self) -> Iterator[tuple[str, Path]]:
        for kind in KINDS:
            base = self.root / kind
            if base.is_dir():
                for p in sorted(base.iterdir()):
                    if p.is_dir() and not p.name.startswith("."):
                        yield kind, p

    def reindex(self) -> int:
        """폴더의 asset.json으로 색인을 다시 만든다. 읽은 에셋 수를 돌려준다."""
        rows = []
        for _kind, folder in self._folders():
            try:
                rows.append(self._index_row(json.loads((folder / "asset.json").read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError):
                continue  # verify가 보고한다
        with self._lock, self._db() as con:
            con.execute("DELETE FROM assets")
            con.executemany("INSERT OR REPLACE INTO assets VALUES (?,?,?,?,?,?)", rows)
        return len(rows)

    # ================================================================ 코드명

    def categories(self, kind: str) -> list[str]:
        """종류에서 고를 수 있는 분류."""
        return list(self._prefix.get(kind, {}))

    def next_code(self, kind: str, category: str | None = None, name_en: str | None = None) -> str:
        """다음 코드명을 예약해 돌려준다 (FR-1b). 예약했으므로 두 번 부르면 다른 코드가 나온다."""
        if kind == "paint":
            prefix = self._paint_prefix
        else:
            prefix = self._prefix.get(kind, {}).get(category or "")
            if not prefix:
                raise AssetInvalid(f"모르는 분류입니다: {category}")
        with self._lock, self._db() as con:
            taken = {r[0] for r in con.execute("SELECT code FROM assets UNION SELECT code FROM reserved")}
            taken |= {p.name for _, p in self._folders()}
            code = next((c for c in self._candidates(kind, prefix, name_en) if c not in taken), None)
            if code is None:
                raise LibraryError(f"{prefix} 코드 번호를 모두 썼습니다. 코드명을 직접 지정해 주세요.")
            con.execute("INSERT INTO reserved VALUES (?)", (code,))
        return code

    @staticmethod
    def _candidates(kind: str, prefix: str, name_en: str | None) -> Iterator[str]:
        if kind == "furniture":
            for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                for n in range(1, 100):
                    yield f"{prefix}-{letter}{n:02d}"
            return
        words = re.findall(r"[A-Za-z]{2,}", name_en or "")
        stem = words[0].upper()[:6] if words else "GEN"
        for n in range(1, 100):
            yield f"{prefix}-{stem}-{n:02d}"

    # ================================================================ 등록·수정

    def add_draft(self, asset: dict[str, Any], files: Mapping[str, Path] | None = None) -> Asset:
        """에셋을 검수 대기로 등록한다 (FR-2).

        `files`의 키는 역할(`model`, `thumbnail`, `basecolor`…) 또는 폴더 안 상대 경로(`source/front.jpg`,
        사진이면 `files.sources`에도 추가). `code`가 없으면 자동으로 붙인다. 검사에 실패하면 흔적을 남기지 않는다.
        """
        data = copy.deepcopy(asset)
        data.setdefault("schema_version", "1.0")
        data["status"] = "draft"
        for k in ("approved_at", "approved_by"):
            data.pop(k, None)
        data.setdefault("created_at", self.clock().isoformat(timespec="seconds"))
        if data.get("kind") not in KINDS:
            raise AssetInvalid(f"에셋 종류가 틀립니다: {data.get('kind')}")
        if not data.get("code"):
            data["code"] = self.next_code(data["kind"], data.get("category"))
        code = data["code"]
        if not isinstance(code, str) or not _CODE.match(code):
            raise AssetInvalid(f"코드명 형식이 틀립니다: {code}")
        with self._lock:
            if self._find(code) is not None:
                raise AssetExists(f"이미 있는 코드입니다: {code}. 새 형태면 새 코드를 써 주세요.")
            self._store(data, files or {}, base=None)
        return self.get(code)

    def update(self, code: str, changes: Mapping[str, Any], files: Mapping[str, Path] | None = None) -> Asset:
        """에셋 내용·파일을 바꾼다 (치수 고치기·회전·다시 생성용). 상태와 코드는 여기서 바꿀 수 없다.

        `changes`의 값이 None이면 그 항목을 지운다.
        """
        if set(changes) & {"code", "kind", "status", "files"}:
            raise AssetInvalid("코드·종류·상태는 이 함수로 바꿀 수 없습니다.")
        with self._lock:
            cur = self.get(code)
            data = copy.deepcopy(cur.data)
            for k, v in changes.items():
                if v is None:
                    data.pop(k, None)
                else:
                    data[k] = copy.deepcopy(v)
            self._store(data, files or {}, base=cur.folder)
        return self.get(code)

    def _store(self, data: dict[str, Any], files: Mapping[str, Path], base: Path | None) -> None:
        """임시 폴더에 완성한 뒤 이름을 바꿔 넣는다. 실패하면 임시 폴더를 지운다."""
        kind, code = data["kind"], data["code"]
        dest = self.root / kind / code
        tmp = self.root / kind / f".tmp-{code}-{uuid.uuid4().hex[:8]}"
        old = self.root / kind / f".old-{code}-{uuid.uuid4().hex[:8]}"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        try:
            if base is not None:
                shutil.copytree(base, tmp)
            else:
                tmp.mkdir()
            refs = data.setdefault("files", {}) if (files or kind != "paint") else data.get("files", {})
            for key, src in files.items():
                src = Path(src)
                if not src.is_file():
                    raise AssetInvalid(f"파일이 없습니다: {src.name}")
                if key in FILE_NAMES:
                    refs[key] = refs.get(key) or FILE_NAMES[key]
                    if key == "raw" and base is not None:  # 다시 생성한 원본은 옛 원본을 덮지 않음
                        n = len(data.get("generation", {}).get("attempts", []))
                        refs[key] = f"raw/attempt-{max(n, 1)}.glb"
                    rel = _safe_rel(refs[key])
                else:
                    rel = _safe_rel(key)
                    roles = {v for k, v in refs.items() if k != "sources"}
                    if key not in roles and key not in refs.setdefault("sources", []):
                        refs["sources"].append(key)
                target = tmp / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target)
            errors = schema_errors(data, "asset.schema.json")
            if errors:
                raise AssetInvalid(f"{code} 정보가 형식에 맞지 않습니다: " + "; ".join(errors[:5]))
            missing = [r for r in _referenced(data) if not (tmp / _safe_rel(r)).is_file()]
            if missing:
                raise AssetInvalid(f"{code}의 파일이 없습니다: {', '.join(missing)}")
            write_json_atomic(tmp / "asset.json", data)
            if base is not None:
                os.replace(dest, old)
                try:
                    os.replace(tmp, dest)
                except OSError:
                    os.replace(old, dest)
                    raise
            else:
                os.replace(tmp, dest)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.rmtree(old, ignore_errors=True)
        self._index_put(data)

    # ================================================================ 상태

    def _set_status(self, code: str, to: str, edit: Callable[[dict[str, Any]], None] | None = None) -> Asset:
        with self._lock:
            a = self.get(code)
            if (a.status, to) not in TRANSITIONS:
                raise StatusError(
                    f"{code}는 '{STATUS_KO[a.status]}' 상태라 '{STATUS_KO[to]}'(으)로 바꿀 수 없습니다."
                )
            data = copy.deepcopy(a.data)
            data["status"] = to
            if edit:
                edit(data)
            errors = schema_errors(data, "asset.schema.json")
            if errors:
                raise AssetInvalid(f"{code} 정보가 형식에 맞지 않습니다: " + "; ".join(errors[:5]))
            write_json_atomic(a.folder / "asset.json", data)
            self._index_put(data)
        return self.get(code)

    def approve(self, code: str, by: str) -> Asset:
        """검수 대기 → 승인. 색이 정해지지 않은 색상 변형이 있으면 거부한다."""
        blank = [
            v["name_ko"]
            for v in self.get(code).data.get("variants", [])
            if v["id"] != "default" and not v.get("color_hex")
        ]
        if blank:
            raise StatusError(f"{code}의 색을 먼저 골라 주세요: {', '.join(blank)}")

        def edit(d: dict[str, Any]) -> None:
            d["approved_at"] = self.clock().isoformat(timespec="seconds")
            d["approved_by"] = by
            attempts = d.get("generation", {}).get("attempts", [])
            if attempts and attempts[-1]["result"] == "success":
                attempts[-1]["result"] = "approved"

        return self._set_status(code, "approved", edit)

    def reject(self, code: str, reason: str) -> Asset:
        """검수 대기 → 반려. 이유를 기록한다."""

        def edit(d: dict[str, Any]) -> None:
            d["notes"] = "\n".join(x for x in (d.get("notes"), f"반려: {reason}") if x)
            attempts = d.get("generation", {}).get("attempts", [])
            if attempts and attempts[-1]["result"] == "success":
                attempts[-1].update(result="rejected", reject_reason=reason)

        return self._set_status(code, "rejected", edit)

    def reopen(self, code: str) -> Asset:
        """반려 → 검수 대기 (다시 생성했을 때)."""
        return self._set_status(code, "draft")

    def retire(self, code: str) -> Asset:
        """승인 → 폐기. 폴더와 코드는 남긴다 (옛 버전이 쓰고 있을 수 있음)."""
        return self._set_status(code, "retired")

    # ================================================================ 조회

    def _find(self, code: str) -> Path | None:
        if not _CODE.match(code):
            return None
        for kind in KINDS:
            p = self.root / kind / code
            if (p / "asset.json").is_file():
                return p
        return None

    def __contains__(self, code: str) -> bool:
        return self._find(code) is not None

    def get(self, code: str) -> Asset:
        """코드의 에셋. 없으면 AssetNotFound."""
        folder = self._find(code)
        if folder is None:
            raise AssetNotFound(f"라이브러리에 없는 코드입니다: {code}")
        try:
            data = json.loads((folder / "asset.json").read_text(encoding="utf-8"))
        except ValueError as e:
            raise AssetInvalid(f"{code}의 정보 파일을 읽을 수 없습니다.") from e
        return Asset(data, folder)

    def resolve(self, code: str, variant: str | None = None) -> Resolved:
        """렌더에 필요한 파일·치수·색 (FR-6). 없는 변형이면 기본 변형 + `LIB-010`."""
        a = self.get(code)
        variants = a.data.get("variants", [])
        default = next((v for v in variants if v.get("default")), variants[0] if variants else None)
        picked, notices = default, []
        if variant is not None:
            picked = next((v for v in variants if v["id"] == variant), None)
            if picked is None:
                picked = default
                notices.append(
                    Notice(
                        code="LIB-010",
                        level="warn",
                        message_ko=f"{code}에 색상 '{variant}'이(가) 없어 기본 색상을 씁니다.",
                        ref=code,
                    )
                )
        v = picked or {}
        return Resolved(
            code=code,
            kind=a.kind,
            category=a.category,
            name_ko=a.name_ko,
            status=a.status,
            is_approved=a.status == "approved",
            files={r: a.folder / p for r, p in a.data.get("files", {}).items() if r != "sources"},
            size_mm=a.size_mm,
            variant=v.get("id"),
            color_hex=v.get("color_hex"),
            material_slot=v.get("material_slot"),
            is_default_variant=picked is default,
            finish=a.data.get("finish"),
            paint=a.data.get("paint"),
            notices=notices,
        )

    def search(
        self,
        kind: str | None = None,
        category: str | None = None,
        text: str | None = None,
        status: str | None = "approved",
    ) -> list[Asset]:
        """색인에서 찾는다. text는 코드·이름·메이커·모델명·태그 부분 일치, status=None이면 모든 상태."""
        where, args = ["1=1"], []
        for col, val in (("kind", kind), ("category", category), ("status", status)):
            if val is not None:
                where.append(f"{col} = ?")
                args.append(val)
        for word in (text or "").casefold().split():
            where.append("instr(text, ?) > 0")
            args.append(word)
        with self._db() as con:
            rows = con.execute(
                f"SELECT kind, code, json FROM assets WHERE {' AND '.join(where)} ORDER BY code", args
            ).fetchall()
        return [Asset(json.loads(j), self.root / k / c) for k, c, j in rows]

    def similar(self, code: str, limit: int = 20) -> list[Asset]:
        """같은 분류의 승인된 가구를 치수가 비슷한 순으로 (FR-4)."""
        a = self.get(code)
        if a.size_mm is None:
            return []
        found = [
            x
            for x in self.search(kind="furniture", category=a.category)
            if x.code not in (code, PLACEHOLDER_CODE)
        ]
        return sorted(found, key=lambda x: (_size_gap(x.size_mm, a.size_mm), x.code))[:limit]

    def fits(
        self, code: str, footprint_mm: tuple[float, float], margin_mm: float = 0, allow_rotate: bool = False
    ) -> bool:
        """가로·깊이가 자리 + 여유 이하인가 (FR-5). allow_rotate면 90도 돌린 것도 본다."""
        size = self.get(code).size_mm
        if size is None:
            return False
        w, d = footprint_mm[0] + margin_mm, footprint_mm[1] + margin_mm
        return (size[0] <= w and size[1] <= d) or (allow_rotate and size[1] <= w and size[0] <= d)

    def suggest(
        self, label: str, size_mm: tuple[float, float, float] | None = None, limit: int = 10
    ) -> list[Asset]:
        """도면 이름 문자와 크기로 승인된 가구를 추천한다 (FR-10).

        이름이 겹치는 것 → 같은 분류인 것 순서, 그 안에서 크기 차이가 작은 순. 이름으로 분류를 모르면 크기만 본다.
        """
        key = re.sub(r"\s+", "", label).casefold()
        # 긴 별칭 먼저: "회의테이블"이 "테이블"보다 우선
        category = next(
            (
                c
                for k, c in sorted(self._alias.items(), key=lambda x: (-len(x[0]), x[0]))
                if k.casefold() in key
            ),
            None,
        )
        scored = []
        for a in self.search(kind="furniture"):
            if a.code == PLACEHOLDER_CODE:
                continue
            names = [re.sub(r"\s+", "", t).casefold() for t in (a.name_ko, *a.data.get("tags", []))]
            if key and any(key in n or (len(n) >= 2 and n in key) for n in names):
                rank = 0
            elif category is not None and a.category == category:
                rank = 1
            elif category is None and size_mm is not None:
                rank = 2
            else:
                continue
            gap = _size_gap(a.size_mm, size_mm, 1.0) if size_mm else 0.0
            scored.append((rank, gap, a.code, a))
        return [x[3] for x in sorted(scored, key=lambda x: x[:3])[:limit]]

    # ================================================================ 검사·파일

    def asset_hash(self, code: str) -> str | None:
        """에셋 내용 해시: asset.json + 렌더에 쓰는 파일. 없는 코드면 None."""
        if code not in self:
            return None
        a = self.get(code)
        h = hashlib.sha256(json.dumps(a.data, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        for role in RENDER_FILES:
            p = a.file(role)
            if p is not None and p.is_file():
                h.update(f"|{role}:{self._file_hash(p)}".encode())
        return h.hexdigest()

    def _file_hash(self, path: Path) -> str:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
        if key not in self._hash_cache:
            self._hash_cache[key] = hashlib.sha256(path.read_bytes()).hexdigest()
        return self._hash_cache[key]

    def verify(self) -> list[Problem]:
        """파일 누락, 스키마 위반, 색인과 폴더 불일치를 찾는다 (FR-7)."""
        out: list[Problem] = []
        with self._db() as con:
            indexed = dict(con.execute("SELECT code, json FROM assets").fetchall())
        seen = set()
        for kind, folder in self._folders():
            code = folder.name
            seen.add(code)
            try:
                data = json.loads((folder / "asset.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                out.append(Problem(code, "folder", f"{code}: asset.json이 없거나 읽을 수 없습니다."))
                continue
            errors = schema_errors(data, "asset.schema.json")
            if errors:
                out.append(Problem(code, "schema", f"{code}: 형식이 맞지 않습니다 ({'; '.join(errors[:3])})"))
            if data.get("code") != code or data.get("kind") != kind:
                out.append(Problem(code, "folder", f"{code}: 폴더 이름과 정보의 코드·종류가 다릅니다."))
            for rel in _referenced(data):
                if not (folder / rel).is_file():
                    out.append(Problem(code, "missing_file", f"{code}: 파일이 없습니다 ({rel})"))
            row = indexed.get(code)
            if row is None or json.loads(row) != data:
                out.append(
                    Problem(code, "index", f"{code}: 색인이 폴더와 다릅니다. reindex를 실행해 주세요.")
                )
        for code in sorted(set(indexed) - seen):
            out.append(Problem(code, "index", f"{code}: 색인에는 있지만 폴더가 없습니다."))
        return out

    def files_for_scene(self, scene: Mapping[str, Any]) -> set[Path]:
        """장면에 쓰인 승인된 에셋의 렌더용 파일 (⑤가 업로드). 라이브러리에 없는 코드는 뺀다."""
        out: set[Path] = set()
        for code in {c for c, _, _ in used_codes(dict(scene))}:
            if code not in self:
                continue
            a = self.get(code)
            if a.status == "approved":
                out |= {p for p in (a.file(r) for r in RENDER_FILES) if p is not None}
        return out


def _size_gap(
    a: tuple[float, float, float] | None, b: tuple[float, float, float], height_weight: float = 0.5
) -> float:
    if a is None:
        return float("inf")
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + height_weight * abs(a[2] - b[2])
