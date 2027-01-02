"""장면 명세 pydantic 모델과 읽기·쓰기·검증 (`schemas/scene.schema.json`과 같은 구조).

- `load_scene(path)` : JSON 스키마 검사 → 모델
- `save_scene(scene, path)` : 원자적 저장 (임시 파일 → 이름 바꾸기)
- `validate_semantics(scene, library=None)` : 스키마로 못 잡는 규칙 검사 (docs/scene-spec.md "값 검증")
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Container, Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import LinearRing

from interior3d.common.settings import REPO_ROOT

SCHEMA_VERSION = "1.4"
SCHEMA_DIR = REPO_ROOT / "schemas"

Num = int | float
Point2 = tuple[Num, Num]
Point3 = tuple[Num, Num, Num]
Polygon = list[Point2]
ValueSource = Literal["elevation", "plan", "default", "manual"]
ChangeField = Literal[
    "finishes.floor",
    "finishes.wall",
    "finishes.ceiling",
    "asset_code",
    "variant",
    "finish",
    "countertop_finish",
    "finish_overrides",
    "lighting_preset",
]
#: 상담 화면·자연어 수정에서 바꿀 수 있는 필드 (revision.changes.field)
CHANGE_FIELDS: tuple[str, ...] = ChangeField.__args__  # type: ignore[attr-defined]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Project(_Model):
    id: str
    name: str
    client: str | None = None
    notes: str | None = None


class Source(_Model):
    files: list[str]
    parser_version: str
    parsed_at: str


class Change(_Model):
    target: str
    field: ChangeField
    from_: str | None = Field(alias="from")
    to: str | None
    label_ko: str


class Revision(_Model):
    number: int
    parent: int | None = None
    label: str | None = None
    created_at: str
    created_by: str
    changes: list[Change] = Field(default_factory=list)


class Defaults(_Model):
    ceiling_height: Num
    door_height: Num
    window_sill: Num
    window_head: Num


class FinishOverride(_Model):
    room_id: str
    finish: str


class Wall(_Model):
    id: str
    kind: Literal["wall", "partition"]
    outline: Polygon
    height: Num
    height_source: ValueSource
    finish_overrides: list[FinishOverride] | None = None


class Opening(_Model):
    id: str
    type: Literal["door", "window"]
    block_name: str | None = None
    wall_id: str
    center: Point2
    rotation: Num
    width: Num
    sill_height: Num
    head_height: Num
    height_source: ValueSource
    swing: Literal["left", "right", "double", "sliding", "none"] | None = None
    asset_code: str | None = None


class CeilingZone(_Model):
    outline: Polygon
    height: Num
    height_source: ValueSource


class CeilingPart(_Model):
    outline: Polygon
    bottom: Num
    top: Num
    height_source: ValueSource


class Finishes(_Model):
    floor: str
    wall: str
    ceiling: str


class FinishNote(_Model):
    surface: Literal["floor", "wall", "ceiling", "builtin"]
    wall_id: str | None = None
    builtin_id: str | None = None
    label: str
    color_hex: str | None = None
    tile_mm: tuple[Num, Num] | None = None
    source: Literal["wallpaper_sheet", "floor_pattern", "elevation_text", "plan_text"]


class Room(_Model):
    id: str
    name: str
    outline: Polygon
    ceiling_height: Num
    ceiling_source: ValueSource
    ceiling_zones: list[CeilingZone] | None = None
    ceiling_parts: list[CeilingPart] | None = None
    finishes: Finishes
    lighting_preset: Literal["day", "evening", "warm", "cool"] = "day"
    finish_notes: list[FinishNote] | None = None


class Furniture(_Model):
    id: str
    asset_code: str | None = None
    label: str | None = None
    size: Point3 | None = None
    size_source: ValueSource | None = None
    mount: Literal["floor", "ceiling"] = "floor"
    variant: str | None = None
    position: Point3
    rotation: Num
    room_id: str | None = None
    locked: bool = False


class Builtin(_Model):
    id: str
    kind: Literal["base_cabinet", "wall_cabinet", "tall_cabinet", "wardrobe", "island", "shelf"]
    label: str
    outline: Polygon
    front_edge: int | None = None
    bottom: Num
    height: Num
    height_source: ValueSource
    door_count: int | None = None
    finish: str
    countertop_finish: str | None = None
    symbol: Literal["single_diagonal", "cross", "hidden_outline", "none"] | None = None
    room_id: str | None = None


class Elevation(_Model):
    id: str
    marker_position: Point2 | None = None
    sheet: str | None = None
    face: str | None = None
    room_id: str | None = None
    matched_by: Literal["viewport", "marker"] | None = None
    view_direction: Num
    matched: bool
    wall_ids: list[str] | None = None
    floor_to_ceiling: Num | None = None


class Light(_Model):
    id: str
    kind: Literal["downlight", "ceiling_light", "pendant", "wall_light", "line_light", "cove_light", "other"]
    position: Point3
    size_mm: tuple[Num, Num] | None = None
    rotation: Num | None = None
    room_id: str | None = None
    schedule_code: str | None = None
    label: str | None = None
    color_temp_k: int | None = None
    watt: Num | None = None


class Camera(_Model):
    id: str
    name: str
    room_id: str | None = None
    position: Point3
    target: Point3
    lens_mm: Num
    vertical_correction: bool = True


class Render(_Model):
    width: int
    height: int
    engine: Literal["CYCLES", "EEVEE", "WORKBENCH"]
    samples: int
    lighting_preset: Literal["day", "evening", "warm", "cool"]
    denoise: bool = True


class SceneWarning(_Model):
    code: str
    level: Literal["info", "warn", "error"]
    message_ko: str
    ref: str | None = None


class Scene(_Model):
    """장면 명세 전체."""

    schema_version: str = SCHEMA_VERSION
    project: Project
    units: Literal["mm"] = "mm"
    source: Source
    revision: Revision
    defaults: Defaults
    walls: list[Wall] = Field(default_factory=list)
    openings: list[Opening] = Field(default_factory=list)
    rooms: list[Room] = Field(default_factory=list)
    furniture: list[Furniture] = Field(default_factory=list)
    builtins: list[Builtin] = Field(default_factory=list)
    elevations: list[Elevation] = Field(default_factory=list)
    lights: list[Light] | None = None
    cameras: list[Camera] = Field(default_factory=list)
    render: Render
    warnings: list[SceneWarning] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """JSON으로 쓸 dict. 입력에 없던 기본값은 넣지 않는다 (읽고 쓰면 같은 JSON)."""
        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)

    def all_ids(self) -> list[str]:
        """모든 객체 id (입면·조명·카메라 포함, 중복 그대로)."""
        groups: list[Iterable[Any]] = [
            self.walls,
            self.openings,
            self.rooms,
            self.furniture,
            self.builtins,
            self.elevations,
            self.lights or [],
            self.cameras,
        ]
        return [obj.id for g in groups for obj in g]


# ---------------------------------------------------------------- 읽기·쓰기


class SceneValidationError(ValueError):
    """장면 명세가 스키마나 의미 규칙을 어김. `errors`에 한국어 설명 목록."""

    def __init__(self, message: str, errors: list[str]) -> None:
        super().__init__(message + "\n" + "\n".join(f"- {e}" for e in errors))
        self.errors = errors


@lru_cache(maxsize=4)
def schema_validator(name: str = "scene.schema.json") -> Draft202012Validator:
    """`schemas/<name>` JSON 스키마 검사기."""
    schema = json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def schema_errors(data: dict[str, Any], name: str = "scene.schema.json") -> list[str]:
    """스키마 위반 목록 (없으면 빈 목록)."""
    errs = sorted(schema_validator(name).iter_errors(data), key=lambda e: list(e.path))
    return [f"{'/'.join(map(str, e.path)) or '(최상위)'}: {e.message}" for e in errs]


def scene_from_dict(data: dict[str, Any]) -> Scene:
    """dict → Scene. 스키마 위반이면 SceneValidationError."""
    errors = schema_errors(data)
    if errors:
        raise SceneValidationError("장면 명세가 스키마와 맞지 않습니다.", errors)
    return Scene.model_validate(data)


def load_scene(path: Path) -> Scene:
    """장면 명세 JSON 파일을 읽는다."""
    return scene_from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def write_json_atomic(path: Path, data: Any) -> None:
    """임시 파일에 쓴 뒤 이름을 바꿔 저장한다 (쓰다가 실패해도 기존 파일이 깨지지 않음)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_scene(scene: Scene | dict[str, Any], path: Path, *, check: bool = True) -> None:
    """장면 명세를 저장한다. `check`면 스키마·의미 검사를 통과해야 저장."""
    data = scene.to_dict() if isinstance(scene, Scene) else scene
    if check:
        errors = schema_errors(data)
        if errors:
            raise SceneValidationError("장면 명세가 스키마와 맞지 않아 저장하지 않았습니다.", errors)
        issues = validate_semantics(data)
        if issues:
            raise SceneValidationError(
                "장면 명세 값 검사에 실패해 저장하지 않았습니다.", [i.message_ko for i in issues]
            )
    write_json_atomic(path, data)


# ---------------------------------------------------------------- 의미 검사


class SemanticIssue(BaseModel):
    """의미 규칙 위반 한 건. `rule`은 아래 RULES 중 하나."""

    model_config = ConfigDict(frozen=True)

    rule: str
    message_ko: str
    ref: str | None = None


#: validate_semantics가 검사하는 규칙
RULES = (
    "duplicate_id",
    "missing_ref",
    "opening_height",
    "opening_above_wall",
    "polygon_orientation",
    "polygon_self_intersection",
    "unknown_asset",
    "revision",
)


def signed_area(poly: Iterable[Iterable[float]]) -> float:
    """다각형 부호 면적 (반시계 방향이면 양수)."""
    pts = [tuple(p) for p in poly]
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True)) / 2


def _polygons(s: dict[str, Any]) -> list[tuple[str, list]]:
    out: list[tuple[str, list]] = []
    out += [(w["id"], w["outline"]) for w in s.get("walls", [])]
    out += [(r["id"], r["outline"]) for r in s.get("rooms", [])]
    out += [(b["id"], b["outline"]) for b in s.get("builtins", [])]
    for r in s.get("rooms", []):
        out += [
            (f"{r['id']}.ceiling_zones[{i}]", z["outline"])
            for i, z in enumerate(r.get("ceiling_zones") or [])
        ]
        out += [
            (f"{r['id']}.ceiling_parts[{i}]", c["outline"])
            for i, c in enumerate(r.get("ceiling_parts") or [])
        ]
    return out


def validate_semantics(
    scene: Scene | dict[str, Any],
    library: Container[str] | Callable[[str], bool] | None = None,
) -> list[SemanticIssue]:
    """스키마로는 못 잡는 규칙을 검사해 위반 목록을 돌려준다 (없으면 빈 목록).

    `library`를 주면 가구·문·창 `asset_code`가 그 안에 있는지도 본다 (`code in library` 또는 `library(code)`).
    """
    s = scene.to_dict() if isinstance(scene, Scene) else scene
    issues: list[SemanticIssue] = []

    def add(rule: str, msg: str, ref: str | None = None) -> None:
        issues.append(SemanticIssue(rule=rule, message_ko=msg, ref=ref))

    groups = ["walls", "openings", "rooms", "furniture", "builtins", "elevations", "lights", "cameras"]
    ids = [obj["id"] for g in groups for obj in (s.get(g) or [])]
    seen: set[str] = set()
    for i in ids:
        if i in seen:
            add("duplicate_id", f"id {i}가 두 번 이상 쓰였습니다.", i)
        seen.add(i)
    all_ids = set(ids)

    walls = {w["id"]: w for w in s.get("walls", [])}
    room_ids = {r["id"] for r in s.get("rooms", [])}
    builtin_ids = {b["id"] for b in s.get("builtins", [])}

    def ref_check(owner: str, value: str | None, pool: set[str], what: str) -> None:
        if value is not None and value not in pool:
            add("missing_ref", f"{owner}의 {what} {value}가 장면에 없습니다.", owner)

    for o in s.get("openings", []):
        ref_check(o["id"], o["wall_id"], set(walls), "wall_id")
        if o["head_height"] <= o["sill_height"]:
            add("opening_height", f"{o['id']}의 윗면 높이가 아랫면 높이보다 높아야 합니다.", o["id"])
        wall = walls.get(o["wall_id"])
        if wall is not None and o["head_height"] > wall["height"] + 1e-6:
            add("opening_above_wall", f"{o['id']}의 윗면이 벽 {wall['id']} 높이를 넘습니다.", o["id"])
    for g in ("furniture", "builtins", "cameras", "lights", "elevations"):
        for obj in s.get(g) or []:
            ref_check(obj["id"], obj.get("room_id"), room_ids, "room_id")
    for w in walls.values():
        for ov in w.get("finish_overrides") or []:
            ref_check(w["id"], ov["room_id"], room_ids, "finish_overrides.room_id")
    for e in s.get("elevations", []):
        for wid in e.get("wall_ids") or []:
            ref_check(e["id"], wid, set(walls), "wall_ids")
    for r in s.get("rooms", []):
        for note in r.get("finish_notes") or []:
            ref_check(r["id"], note.get("wall_id"), set(walls), "finish_notes.wall_id")
            ref_check(r["id"], note.get("builtin_id"), builtin_ids, "finish_notes.builtin_id")

    for ref, poly in _polygons(s):
        if signed_area(poly) <= 0:
            add("polygon_orientation", f"{ref}의 다각형이 반시계 방향이 아닙니다.", ref)
        if len(poly) >= 3 and not LinearRing(poly).is_simple:
            add("polygon_self_intersection", f"{ref}의 다각형이 스스로 교차합니다.", ref)

    if library is not None:
        has: Callable[[str], bool] = library if callable(library) else (lambda c: c in library)  # type: ignore[operator]
        for obj in [*s.get("furniture", []), *s.get("openings", [])]:
            code = obj.get("asset_code")
            if code and not has(code):
                add("unknown_asset", f"{obj['id']}의 에셋 {code}가 라이브러리에 없습니다.", obj["id"])

    rev = s.get("revision", {})
    if rev.get("number") == 0 or (rev and rev.get("parent") is None):
        # 도면에서 만든 장면 (리비전 0 또는 다시 해석한 장면, scene-spec 1.3)
        if rev.get("parent") is not None or rev.get("changes"):
            add("revision", "도면에서 만든 장면(리비전 0)은 parent가 없고 changes가 비어 있어야 합니다.")
    elif rev:
        parent = rev.get("parent")
        if parent is None or parent >= rev["number"]:
            add("revision", "리비전 1 이상은 자기보다 작은 parent가 있어야 합니다.")
        if not rev.get("changes"):
            add("revision", "리비전 1 이상은 changes가 있어야 합니다.")
        for c in rev.get("changes", []):
            if c["target"] not in all_ids:
                add("missing_ref", f"리비전 변경 대상 {c['target']}가 장면에 없습니다.", c["target"])
    return issues
