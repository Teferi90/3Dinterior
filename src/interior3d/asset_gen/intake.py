"""등록 접수: 화면·엑셀·AI로 들어온 정보를 검사해 내부 접수 파일을 만든다 (FR-A1, FR-A2).

접수 폴더는 `<data_dir>/intake/<intake_id>/` (photos/, intake.json, state.json). 디자이너가 직접 쓰는 파일이 아니다.
"""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from filelock import FileLock

from interior3d.common.scene_model import write_json_atomic
from interior3d.common.settings import Settings
from interior3d.common.warnings import Level

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIEWS = ("front", "left", "back", "right", "45", "sample")
_VIEW_WORDS = (
    ("45", ("45도", "45")),
    ("front", ("front", "정면")),
    ("left", ("left", "좌측", "왼쪽")),
    ("back", ("back", "뒷면", "후면")),
    ("right", ("right", "우측", "오른쪽")),
)
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
_CODE = re.compile(r"^[A-Z][A-Z0-9]*-[A-Z0-9]+(-[A-Z0-9]+)*$")
_SIZE_KO = ("가로", "깊이", "높이")
_TILE_KO = ("무늬 가로", "무늬 세로")
KINDS = ("furniture", "finish", "paint")
GLOSSES = ("glossy", "satin", "matte")


@dataclass(frozen=True)
class Problem:
    """접수 정보의 문제 하나. `field`는 화면이 빨갛게 표시할 칸."""

    field: str
    message_ko: str
    code: str = "ASSET-002"
    level: Level = "error"


class IntakeRejected(ValueError):
    """필수 항목이 빠져 접수하지 않음."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        self.problems = list(problems)
        super().__init__("; ".join(p.message_ko for p in problems))


def blocking(problems: Sequence[Problem]) -> list[Problem]:
    """접수를 막는 문제만 (오류, 그리고 화면에서 골라야 하는 사진 방향)."""
    return [p for p in problems if p.level == "error" or p.code == "ASSET-003"]


def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 and v == v


def _check_sizes(
    values: Any, field: str, names: tuple[str, ...], limits: tuple[float, float], what: str
) -> list[Problem]:
    if not isinstance(values, (list, tuple)) or len(values) != len(names):
        return [Problem(field, f"{what}({'·'.join(names)})를 넣어 주세요.")]
    out = []
    for i, (v, name) in enumerate(zip(values, names, strict=True)):
        if not _number(v):
            out.append(Problem(f"{field}[{i}]", f"{name}를 mm 숫자로 넣어 주세요."))
        elif not limits[0] <= v <= limits[1]:
            out.append(Problem(f"{field}[{i}]", f"치수를 확인해 주세요: {name} {v:g}mm", "ASSET-002", "warn"))
    return out


def validate_intake(
    data: Mapping[str, Any],
    categories: Mapping[str, Sequence[str]] | None = None,
    size_limits: tuple[float, float] = (50, 10000),
) -> list[Problem]:
    """접수 정보를 검사한다 (FR-A1). categories는 {종류: 고를 수 있는 분류}."""
    out: list[Problem] = []
    kind = data.get("kind")
    if kind not in KINDS:
        return [Problem("kind", "종류(가구·마감재·페인트)를 골라 주세요.")]
    if not str(data.get("name_ko") or "").strip():
        out.append(Problem("name_ko", "이름을 넣어 주세요."))
    if kind != "paint":
        cat = data.get("category")
        allowed = (categories or {}).get(kind)
        if not cat or (allowed is not None and cat not in allowed):
            out.append(Problem("category", "분류를 목록에서 골라 주세요."))
    photos = data.get("photos") or []
    if kind == "furniture":
        views = [p.get("view") for p in photos]
        if photos and None in views:
            out.append(
                Problem(
                    "photos",
                    "사진마다 방향(정면·왼쪽·뒷면·오른쪽·45도)을 골라 주세요. "
                    "엑셀로 접수할 때는 사진 파일 이름에 방향을 넣으면 됩니다 (예: 정면.jpg, 왼쪽.jpg).",
                    "ASSET-003",
                    "warn",
                )
            )
        elif "front" not in views:
            out.append(Problem("photos", "정면 사진을 1장 넣어 주세요."))
        dup = {v for v in views if v is not None and v != "45" and views.count(v) > 1}
        if dup:
            out.append(Problem("photos", "같은 방향 사진이 두 장입니다. 방향마다 1장만 골라 주세요."))
        out += _check_sizes(data.get("size_mm"), "size_mm", _SIZE_KO, size_limits, "치수")
        for i, v in enumerate(data.get("variants") or []):
            if not str(v.get("name_ko") or "").strip():
                out.append(Problem(f"variants[{i}].name_ko", "색상 이름을 넣어 주세요."))
            if v.get("color_hex") and not _HEX.match(v["color_hex"]):
                out.append(Problem(f"variants[{i}].color_hex", "색상 코드는 #RRGGBB 형식입니다."))
    elif kind == "finish":
        if not photos:
            out.append(Problem("photos", "샘플 사진을 1장 넣어 주세요."))
        # 벽지·필름 한 폭이 10m를 넘지 않고, 작은 모자이크 타일은 50mm보다 작을 수 있다
        out += _check_sizes(data.get("tile_mm"), "tile_mm", _TILE_KO, (5, size_limits[1]), "무늬 실제 크기")
    elif not _HEX.match(str(data.get("color_hex") or "")):
        out.append(Problem("color_hex", "색을 고르거나 색상 코드(#RRGGBB)를 넣어 주세요."))
    if data.get("gloss") is not None and data["gloss"] not in GLOSSES:
        out.append(Problem("gloss", "광택을 목록(유광·반광·무광)에서 골라 주세요."))
    if data.get("code") and not _CODE.match(str(data["code"])):
        out.append(Problem("code", "코드명은 영문 대문자·숫자·하이픈만 씁니다 (예: SOFA-A01)."))
    ai = data.get("ai_filled")
    if ai and ai.get("fields") and ai.get("confirmed") is not True:
        out.append(Problem("ai_filled", "AI가 읽은 칸이 맞는지 확인해 주세요."))
    return out


def guess_views(names: Sequence[str]) -> list[str | None]:
    """파일 이름의 방향 단어로 사진 방향을 정한다 (FR-A2). 모르면 None, 1장뿐이면 front."""
    out: list[str | None] = []
    for name in names:
        # macOS에서 온 파일 이름은 한글이 풀려 있어(NFD) 합친 뒤 비교한다
        stem = unicodedata.normalize("NFC", Path(name).stem).lower()
        view = None
        for v, words in _VIEW_WORDS:
            hit = any(re.search(rf"(?<!\d){w}(?!\d)", stem) if w == "45" else w in stem for w in words)
            if hit:
                view = v
                break
        out.append(view)
    if len(out) == 1 and out[0] is None:
        return ["front"]
    return out


def list_photos(folder: Path) -> list[Path]:
    """폴더 안의 사진 파일 (이름 순)."""
    return sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in PHOTO_EXTS)


def _now() -> datetime:
    return datetime.now().astimezone()


class IntakeStore:
    """접수 폴더 읽기·쓰기."""

    def __init__(
        self,
        root: Path,
        settings: Settings,
        *,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self.root = Path(root)
        self.clock = clock
        lib = settings.as_dict().get("library", {})
        self.categories = {
            "furniture": list(lib.get("furniture_prefix", {})),
            "finish": list(lib.get("finish_prefix", {})),
        }
        lo, hi = settings.get("asset_gen", "size_check_mm", [50, 10000])
        self.size_limits = (float(lo), float(hi))

    @classmethod
    def from_settings(cls, settings: Settings) -> IntakeStore:
        """`<data_dir>/intake`를 연다."""
        return cls(settings.data_dir / "intake", settings)

    def validate(self, data: Mapping[str, Any]) -> list[Problem]:
        """설정의 분류 목록·치수 범위로 검사한다."""
        return validate_intake(data, self.categories, self.size_limits)

    def create(self, data: Mapping[str, Any], photos: Sequence[Path] = (), source: str = "form") -> str:
        """검사에 통과한 정보를 접수하고 접수 번호를 돌려준다. 막는 문제가 있으면 IntakeRejected.

        `data["photos"]`가 없으면 파일 이름으로 방향을 정한다. 있으면 `photos`와 같은 순서여야 한다.
        """
        rec = {k: v for k, v in dict(data).items() if v not in (None, "", [])}
        photos = [Path(p) for p in photos]
        given = rec.get("photos")
        if given is not None and len(given) != len(photos):
            raise ValueError("사진 정보와 사진 파일 수가 다릅니다")
        if rec.get("kind") == "finish":
            views: list[str | None] = ["sample"] * len(photos)
        elif given is not None:
            views = [g.get("view") for g in given]
        else:
            views = guess_views([p.name for p in photos])
        names: list[str] = []
        for p in photos:
            name = re.sub(r'[\\/:*?"<>|]', "_", p.name)
            while name in names:
                name = "_" + name
            names.append(name)
        rec["photos"] = [{"file": f"photos/{n}", "view": v} for n, v in zip(names, views, strict=True)]
        bad = blocking(self.validate(rec))
        if bad:
            raise IntakeRejected(bad)
        self.root.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.root / ".intake.lock")):
            day = self.clock().strftime("%Y%m%d")
            n = max((int(p.name[-4:]) for p in self.root.glob(f"{day}-[0-9][0-9][0-9][0-9]")), default=0) + 1
            iid = f"{day}-{n:04d}"
            folder = self.root / iid
            (folder / "photos").mkdir(parents=True)
        try:
            for p, name in zip(photos, names, strict=True):
                shutil.copyfile(p, folder / "photos" / name)
            rec = {"intake_id": iid, **rec, "code": rec.get("code"), "source": source}
            write_json_atomic(folder / "intake.json", rec)
            self.set_state(iid, status="pending")
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return iid

    def folder(self, intake_id: str) -> Path:
        """접수 폴더."""
        if not re.fullmatch(r"[0-9A-Za-z-]+", intake_id):
            raise KeyError(intake_id)
        return self.root / intake_id

    def load(self, intake_id: str) -> dict[str, Any]:
        """접수 정보. 없으면 KeyError."""
        path = self.folder(intake_id) / "intake.json"
        if not path.is_file():
            raise KeyError(intake_id)
        return json.loads(path.read_text(encoding="utf-8"))

    def state(self, intake_id: str) -> dict[str, Any]:
        """처리 상태 `{status: pending|registered|failed, code, attempts}`."""
        path = self.folder(intake_id) / "state.json"
        if not path.is_file():
            return {"status": "pending"}
        return json.loads(path.read_text(encoding="utf-8"))

    def set_state(self, intake_id: str, **values: Any) -> None:
        """처리 상태를 바꾼다."""
        path = self.folder(intake_id) / "state.json"
        cur = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        write_json_atomic(path, {**cur, **values})

    def pending(self) -> list[str]:
        """아직 라이브러리에 등록되지 않은 접수 번호 (실패한 것 포함)."""
        if not self.root.is_dir():
            return []
        ids = sorted(p.name for p in self.root.iterdir() if (p / "intake.json").is_file())
        return [i for i in ids if self.state(i)["status"] != "registered"]
