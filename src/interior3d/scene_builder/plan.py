"""④ 계획 층: 장면 명세 → "만들 것 목록" (bpy 없음, docs/modules/04-scene-assembler.md 2장).

mm → m 변환은 이 파일에서만 한다 (FR-1). 결과(`BuildPlan`)는 JSON으로 바꿔 Blender 실행 층에 넘긴다.
"""

from __future__ import annotations

import hashlib
import json
import math
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient

from interior3d.common.scene_model import Scene, validate_semantics
from interior3d.common.warnings import Notice

if TYPE_CHECKING:
    from interior3d.library import Library, Resolved

PRESETS_PATH = Path(__file__).with_name("presets.toml")
PLAN_VERSION = "0.4.0"
SENSOR_MM = 36.0  # Blender 기본 센서 폭 = 35mm 환산 초점거리 기준

#: preview = 검수 대기 에셋도 쓰고 경량 모델, final = 승인된 에셋만 쓰고 렌더용 모델
Mode = Literal["preview", "final"]
Vec3 = tuple[float, float, float]


def m(v: float) -> float:
    """mm → m (FR-1). 이 모듈 밖에서는 쓰지 않는다."""
    return round(v / 1000.0, 6)


def load_presets(path: Path | None = None) -> dict[str, Any]:
    """`presets.toml`을 읽는다."""
    with open(path or PRESETS_PATH, "rb") as f:
        return tomllib.load(f)


@dataclass
class MaterialSpec:
    """재질 하나. key는 마감재 코드 또는 `#RRGGBB` 또는 내부 이름(`_core` 등)."""

    key: str
    kind: str  # finish | color | internal
    color_hex: str
    roughness: float = 0.5
    transparent: bool = False
    textures: dict[str, str] = field(default_factory=dict)  # basecolor·normal·roughness → 파일 경로
    tile_m: tuple[float, float] | None = None  # 무늬 1장의 실제 크기


@dataclass
class AssetItem:
    """라이브러리 GLB를 놓은 가구 하나. 같은 file은 한 번만 가져와 메시를 함께 쓴다 (FR-12)."""

    name: str
    code: str
    file: str
    location: Vec3
    rotation_z: float
    size: Vec3
    label: str = ""
    variant: str | None = None
    material_slot: str | None = None  # color_hex로 바꿀 재질 (None이면 원래 색)
    color_hex: str | None = None


@dataclass
class MeshItem:
    """메시 객체 하나 (꼭짓점은 m)."""

    name: str
    collection: str
    verts: list[Vec3]
    faces: list[tuple[int, ...]]
    face_materials: list[int]
    materials: list[str]
    label: str = ""
    props: dict[str, Any] = field(default_factory=dict)


@dataclass
class Cutter:
    """벽에서 빼는 상자 (FR-6). center·size는 m, rotation_z는 도."""

    name: str
    opening_id: str
    targets: list[str]
    center: Vec3
    size: Vec3
    rotation_z: float


@dataclass
class CameraItem:
    """카메라. rotation은 XYZ 오일러 도."""

    name: str
    label: str
    location: Vec3
    rotation: Vec3
    lens_mm: float
    shift_x: float
    shift_y: float
    sensor_mm: float = SENSOR_MM


@dataclass
class LightItem:
    """광원. kind: area_disk | area_square | area_rect | point | sun.

    energy_w는 W, 해(sun)만 W/㎡. visible=False면 카메라·반사에 광원 모양이 보이지 않는다.
    """

    name: str
    kind: str
    location: Vec3
    size: tuple[float, float]
    energy_w: float
    color_temp_k: int
    rotation: Vec3 = (0.0, 0.0, 0.0)
    visible: bool = True


@dataclass
class BuildPlan:
    """조립 계획 전체. `to_json`으로 Blender 실행 층에 넘긴다."""

    project_id: str
    revision: int
    meshes: list[MeshItem]
    cutters: list[Cutter]
    materials: dict[str, MaterialSpec]
    cameras: list[CameraItem]
    lights: list[LightItem]
    render: dict[str, Any]
    warnings: list[dict[str, Any]]
    assets: list[AssetItem] = field(default_factory=list)
    lighting: dict[str, Any] = field(default_factory=dict)  # 하늘·노출·흰색 기준 (FR-18, FR-19)
    cycles: dict[str, Any] = field(default_factory=dict)  # 최종 렌더 품질 값
    mode: str = "preview"
    plan_version: str = PLAN_VERSION

    def mesh(self, name: str) -> MeshItem:
        """이름으로 메시를 찾는다."""
        return next(x for x in self.meshes if x.name == name)

    def to_dict(self) -> dict[str, Any]:
        """JSON으로 쓸 수 있는 dict."""
        return asdict(self)

    def to_json(self) -> str:
        """정렬된 JSON 문자열 (같은 입력 → 같은 문자열, FR-3)."""
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class PlanError(ValueError):
    """장면 명세 검증 실패 (SCENE-001)."""

    def __init__(self, message_ko: str, issues: list[Any]) -> None:
        super().__init__(message_ko)
        self.issues = issues


# --- 기하 도우미 -----------------------------------------------------------------


class _MeshBuf:
    """꼭짓점을 공유하며 면을 모으는 도우미 (mm로 받아 m로 저장)."""

    def __init__(self) -> None:
        self.verts: list[Vec3] = []
        self.index: dict[Vec3, int] = {}
        self.faces: list[tuple[int, ...]] = []
        self.face_mat: list[int] = []
        self.materials: list[str] = []

    def mat(self, key: str) -> int:
        if key not in self.materials:
            self.materials.append(key)
        return self.materials.index(key)

    def v(self, x: float, y: float, z: float) -> int:
        k = (m(x), m(y), m(z))
        if k not in self.index:
            self.index[k] = len(self.verts)
            self.verts.append(k)
        return self.index[k]

    def face(self, pts: list[Vec3], mat: str) -> None:
        idx = tuple(self.v(*p) for p in pts)
        if len(set(idx)) < 3:
            return
        self.faces.append(idx)
        self.face_mat.append(self.mat(mat))

    def item(self, name: str, collection: str, label: str = "", **props: Any) -> MeshItem:
        return MeshItem(name, collection, self.verts, self.faces, self.face_mat, self.materials, label, props)


def _triangles(poly: Polygon) -> list[list[tuple[float, float]]]:
    """다각형(구멍 포함)을 반시계 삼각형으로 나눈다."""
    out = []
    for t in shapely.constrained_delaunay_triangles(poly).geoms:
        t = orient(t, sign=1.0)
        out.append([(x, y) for x, y in list(t.exterior.coords)[:3]])
    out.sort()
    return out


def _cap(buf: _MeshBuf, poly: Polygon, z: float, up: bool, mat: str) -> None:
    for tri in _triangles(poly):
        pts = [(x, y, z) for x, y in tri]
        buf.face(pts if up else pts[::-1], mat)


def _prism(buf: _MeshBuf, poly: Polygon, lo: float, hi: float, mat: str) -> None:
    """다각형을 lo~hi로 채운 닫힌 덩어리."""
    _cap(buf, poly, lo, False, mat)
    _cap(buf, poly, hi, True, mat)
    ring = list(poly.exterior.coords)[:-1]
    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
        buf.face([(a[0], a[1], lo), (b[0], b[1], lo), (b[0], b[1], hi), (a[0], a[1], hi)], mat)


def _ccw(outline: list[list[float]]) -> list[tuple[float, float]]:
    p = orient(Polygon(outline), sign=1.0)
    return [(x, y) for x, y in list(p.exterior.coords)[:-1]]


def _box(buf: _MeshBuf, center: Vec3, size: Vec3, rot_deg: float, mat: str) -> None:
    """mm 상자 (center는 바닥면이 아닌 상자 중심)."""
    cx, cy, cz = center
    sx, sy, sz = (s / 2 for s in size)
    a = math.radians(rot_deg)
    c, s = math.cos(a), math.sin(a)
    corners = [
        (cx + dx * c - dy * s, cy + dx * s + dy * c)
        for dx, dy in ((-sx, -sy), (sx, -sy), (sx, sy), (-sx, sy))
    ]
    lo = [(x, y, cz - sz) for x, y in corners]
    hi = [(x, y, cz + sz) for x, y in corners]
    buf.face(lo[::-1], mat)
    buf.face(hi, mat)
    for i in range(4):
        j = (i + 1) % 4
        buf.face([lo[i], lo[j], hi[j], hi[i]], mat)


# --- 장면 → 계획 -------------------------------------------------------------------


def build_plan(
    scene: Scene | dict[str, Any],
    presets: dict[str, Any] | None = None,
    library: Library | None = None,
    mode: Mode = "preview",
) -> BuildPlan:
    """장면 명세 하나를 조립 계획으로 바꾼다 (FR-4: 의미 검사 실패면 PlanError).

    library가 없으면 가구는 회색 상자, 마감은 머리글자별 단색으로 만든다.
    """
    data = scene.to_dict() if isinstance(scene, Scene) else scene
    issues = validate_semantics(data)
    if issues:
        raise PlanError("장면 명세 검증에 실패해 조립을 멈췄습니다 (SCENE-001).", issues)
    pr = presets or load_presets()
    g = pr["geometry"]
    warnings: list[dict[str, Any]] = []
    rooms = {r["id"]: r for r in data["rooms"]}
    room_polys = {rid: Polygon(r["outline"]) for rid, r in rooms.items()}
    used: set[str] = set()

    meshes: list[MeshItem] = []
    wall_polys: dict[str, Polygon] = {}
    for w in data["walls"]:
        meshes.append(_wall(w, rooms, room_polys, g, used))
        wall_polys[w["id"]] = Polygon(w["outline"])
    meshes += _shell(data["rooms"], room_polys, data["walls"], wall_polys, g, used)
    cutters: list[Cutter] = []
    for o in data["openings"]:
        cut, item = _opening(o, wall_polys, g)
        cutters.append(cut)
        meshes.append(item)
        used.update(item.materials)
    for r in data["rooms"]:
        for it in _room(r):
            meshes.append(it)
            used.update(it.materials)
    for b in data.get("builtins", []):
        it = _builtin(b, g)
        meshes.append(it)
        used.update(it.materials)
    assets: list[AssetItem] = []
    placed: list[_Placed] = []
    for f in data.get("furniture", []):
        res = _resolve_asset(f, library, mode, warnings)
        item, size = _furniture(f, rooms, data["defaults"], res, mode)
        if isinstance(item, AssetItem):
            assets.append(item)
        else:
            meshes.append(item)
            used.update(item.materials)
        placed.append(_placed(f, item, size, res))
    warnings += _overlaps(placed, data["walls"], pr["collision"])
    cameras = [_camera(c) for c in data.get("cameras", [])]
    solids = placed + [_placed_builtin(b) for b in data.get("builtins", [])]
    warnings += _camera_warnings(data.get("cameras", []), room_polys, wall_polys, solids)
    look = pr["lighting"][data["render"]["lighting_preset"]]
    windows = _outside_windows(data["openings"], wall_polys, room_polys, g["default_wall_thickness_mm"])
    sun, lighting = _sun_and_sky(_sun_side(data["openings"], room_polys, windows), look)
    lights = [sun, *_window_lights(windows, look), *_lights(data, pr["lights"], look)]
    materials = {k: _material(k, pr, library, mode, warnings) for k in sorted(used)}
    return BuildPlan(
        project_id=data["project"]["id"],
        revision=data["revision"]["number"],
        meshes=meshes,
        cutters=cutters,
        materials=materials,
        cameras=cameras,
        lights=lights,
        render=dict(data.get("render", {})),
        warnings=warnings,
        assets=assets,
        lighting=lighting,
        cycles=dict(pr["cycles"]),
        mode=mode,
    )


def _warn(code: str, message_ko: str, ref: str) -> dict[str, Any]:
    return Notice(code=code, level="warn", message_ko=message_ko, ref=ref).to_dict()


def _wall(
    w: dict[str, Any],
    rooms: dict[str, dict[str, Any]],
    room_polys: dict[str, Polygon],
    g: dict[str, Any],
    used: set[str],
) -> MeshItem:
    """벽 = 외곽을 높이만큼 올린 입체 (FR-5). 옆면 마감은 그 면이 보는 실에서 (FR-9)."""
    buf = _MeshBuf()
    pts = _ccw(w["outline"])
    poly = Polygon(pts)
    h = w["height"]
    _cap(buf, poly, 0.0, False, "_core")
    _cap(buf, poly, h, True, "_core")
    overrides = {o["room_id"]: o["finish"] for o in w.get("finish_overrides", [])}
    probe = g["wall_face_probe_mm"]
    faces_by_room: dict[str, str] = {}
    for i, a in enumerate(pts):
        b = pts[(i + 1) % len(pts)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length < 1e-6:
            continue
        nx, ny = dy / length, -dx / length  # 반시계 외곽의 바깥 법선
        mid = ((a[0] + b[0]) / 2 + nx * probe, (a[1] + b[1]) / 2 + ny * probe)
        rid = next((k for k, p in sorted(room_polys.items()) if p.contains(Point(mid))), None)
        mat = "_core"
        if rid:
            mat = overrides.get(rid) or rooms[rid]["finishes"]["wall"]
            faces_by_room[rid] = mat
        buf.face([(a[0], a[1], 0), (b[0], b[1], 0), (b[0], b[1], h), (a[0], a[1], h)], mat)
    used.update(buf.materials)
    return buf.item(w["id"], "Walls", kind=w["kind"], face_finish_by_room=faces_by_room)


def _thickness(poly: Polygon | None, center: tuple[float, float], rot: float, default: float) -> float:
    """개구부 중심에서 벽 법선 방향으로 잰 벽 두께."""
    if poly is None:
        return default
    a = math.radians(rot)
    nx, ny = -math.sin(a), math.cos(a)
    line = LineString(
        [(center[0] - nx * 2000, center[1] - ny * 2000), (center[0] + nx * 2000, center[1] + ny * 2000)]
    )
    cut = line.intersection(poly)
    return round(cut.length, 3) if cut.length > 1 else default


def _opening(o: dict[str, Any], walls: dict[str, Polygon], g: dict[str, Any]) -> tuple[Cutter, MeshItem]:
    """개구부: 벽 구멍 상자(FR-6) + 기본 문·창 프리셋(FR-7)."""
    cx, cy = o["center"]
    rot = o["rotation"]
    sill, head, width = o["sill_height"], o["head_height"], o["width"]
    t = _thickness(walls.get(o["wall_id"]), (cx, cy), rot, g["default_wall_thickness_mm"])
    depth = t + g["cutter_extra_mm"]
    a = math.radians(rot)
    c, s = math.cos(a), math.sin(a)
    foot = Polygon(
        [
            (cx + dx * c - dy * s, cy + dx * s + dy * c)
            for dx, dy in (
                (-width / 2, -depth / 2),
                (width / 2, -depth / 2),
                (width / 2, depth / 2),
                (-width / 2, depth / 2),
            )
        ]
    )
    targets = sorted(k for k, p in walls.items() if p.intersects(foot) and p.intersection(foot).area > 1.0)
    if o["wall_id"] in walls and o["wall_id"] not in targets:
        targets.insert(0, o["wall_id"])
    cutter = Cutter(
        name=f"{o['id']}_cut",
        opening_id=o["id"],
        targets=targets,
        center=(m(cx), m(cy), m((sill + head) / 2)),
        size=(m(width), m(depth), m(head - sill)),
        rotation_z=rot,
    )
    buf = _MeshBuf()
    h = head - sill
    zc = (sill + head) / 2
    if o["type"] == "door":
        fw = g["door_frame_mm"]
        _box(buf, _local(cx, cy, rot, -width / 2 + fw / 2, 0, zc), (fw, t, h), rot, "_frame")
        _box(buf, _local(cx, cy, rot, width / 2 - fw / 2, 0, zc), (fw, t, h), rot, "_frame")
        _box(buf, _local(cx, cy, rot, 0, 0, head - fw / 2), (width - 2 * fw, t, fw), rot, "_frame")
        _box(
            buf,
            _local(cx, cy, rot, 0, 0, sill + (h - fw) / 2),
            (width - 2 * fw, g["door_leaf_thickness_mm"], h - fw),
            rot,
            "_door_leaf",
        )
    else:
        fw, fd = g["window_frame_mm"], g["window_frame_depth_mm"]
        _box(buf, _local(cx, cy, rot, -width / 2 + fw / 2, 0, zc), (fw, fd, h), rot, "_frame")
        _box(buf, _local(cx, cy, rot, width / 2 - fw / 2, 0, zc), (fw, fd, h), rot, "_frame")
        _box(buf, _local(cx, cy, rot, 0, 0, sill + fw / 2), (width - 2 * fw, fd, fw), rot, "_frame")
        _box(buf, _local(cx, cy, rot, 0, 0, head - fw / 2), (width - 2 * fw, fd, fw), rot, "_frame")
        _box(buf, _local(cx, cy, rot, 0, 0, zc), (fw, fd, h - 2 * fw), rot, "_frame")  # 중간 창살
        _box(buf, (cx, cy, zc), (width - 2 * fw, g["glass_thickness_mm"], h - 2 * fw), rot, "_glass")
    return cutter, buf.item(o["id"], "Openings", type=o["type"], wall_thickness=t)


def _local(cx: float, cy: float, rot: float, u: float, v: float, z: float) -> Vec3:
    a = math.radians(rot)
    return (cx + u * math.cos(a) - v * math.sin(a), cy + u * math.sin(a) + v * math.cos(a), z)


def _room(r: dict[str, Any]) -> list[MeshItem]:
    """바닥(Z=0, 위를 봄)과 천장(Z=천장고, 아래를 봄). 우물천장·내림천장은 그 영역만 옮기고 옆면,
    간접조명 단의 선반·턱은 천장 마감의 덩어리 (FR-8)."""
    poly = orient(Polygon(r["outline"]), sign=1.0)
    floor = _MeshBuf()
    _cap(floor, poly, 0.0, True, r["finishes"]["floor"])
    ceil = _MeshBuf()
    ch = r["ceiling_height"]
    cmat = r["finishes"]["ceiling"]
    zones = [
        (orient(Polygon(z["outline"]), sign=1.0).intersection(poly), z["height"])
        for z in r.get("ceiling_zones", [])
    ]
    zones = [(z, h) for z, h in zones if isinstance(z, Polygon) and not z.is_empty and z.area > 1.0]
    zones.sort(key=lambda zh: -zh[0].area)  # 안쪽 영역이 바깥 영역보다 뒤에 오게
    main = poly
    for z, _ in zones:
        main = main.difference(z)
    for part in getattr(main, "geoms", [main]):
        if isinstance(part, Polygon) and part.area > 1.0:
            _cap(ceil, orient(part, sign=1.0), ch, False, cmat)
    for k, (z, zh) in enumerate(zones):
        around = next((h for o, h in reversed(zones[:k]) if o.buffer(1.0).contains(z)), ch)
        inner = shapely.unary_union([o for o, _ in zones[k + 1 :]])
        rest = z.difference(inner)
        for part in getattr(rest, "geoms", [rest]):
            if isinstance(part, Polygon) and part.area > 1.0:
                _cap(ceil, orient(part, sign=1.0), zh, False, cmat)
        lo, hi = sorted((around, zh))
        ring = list(z.exterior.coords)[:-1]
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            # 우물은 안쪽에서, 내림천장은 바깥에서 보이게 (반시계 외곽 기준)
            side = [(b[0], b[1], lo), (a[0], a[1], lo), (a[0], a[1], hi), (b[0], b[1], hi)]
            ceil.face(side if zh > around else side[::-1], cmat)
    for c in r.get("ceiling_parts") or []:
        _prism(ceil, orient(Polygon(c["outline"]), sign=1.0), c["bottom"], c["top"], cmat)
    zinfo = [{"height": m(h), "area_m2": round(z.area / 1e6, 4)} for z, h in zones]
    return [
        floor.item(f"{r['id']}_floor", "Rooms", label=r["name"], room_id=r["id"]),
        ceil.item(
            f"{r['id']}_ceiling", "Rooms", label=r["name"], room_id=r["id"], ceiling=m(ch), zones=zinfo
        ),
    ]


def _shell(
    rooms: list[dict[str, Any]],
    room_polys: dict[str, Polygon],
    walls: list[dict[str, Any]],
    wall_polys: dict[str, Polygon],
    g: dict[str, Any],
    used: set[str],
) -> list[MeshItem]:
    """집 전체의 윗막이·아랫막이. 실 외곽과 벽 사이의 작은 틈으로 하늘이 보이거나 빛이 새지 않게 한다."""
    reach = g["shell_gap_mm"]
    area = shapely.unary_union([*room_polys.values(), *wall_polys.values()])
    area = area.buffer(reach, join_style="mitre").buffer(-reach, join_style="mitre")
    parts = [Polygon(p.exterior) for p in getattr(area, "geoms", [area]) if isinstance(p, Polygon)]
    tops = [w["height"] for w in walls] + [r["ceiling_height"] for r in rooms]
    tops += [z["height"] for r in rooms for z in r.get("ceiling_zones", [])]
    out = []
    for name, z, up in (("SHELL-BOTTOM", -10.0, True), ("SHELL-TOP", max(tops) + 10.0, False)):
        buf = _MeshBuf()
        for p in parts:
            _cap(buf, p, z, up, "_core")
        out.append(buf.item(name, "Shell"))
    used.add("_core")
    return out


def _builtin(b: dict[str, Any], g: dict[str, Any]) -> MeshItem:
    """붙박이: 몸통 + 문짝(균등 분할) + 상판·걸레받이 (FR-10)."""
    pts = [(float(x), float(y)) for x, y in b["outline"]]
    fe = b.get("front_edge", 0) % len(pts)
    p0, p1 = pts[fe], pts[(fe + 1) % len(pts)]
    poly = Polygon(pts)
    cen = poly.centroid
    if (p1[0] - p0[0]) * (cen.y - p0[1]) - (p1[1] - p0[1]) * (cen.x - p0[0]) < 0:
        p0, p1 = p1, p0  # 몸통이 앞면 왼쪽(안쪽)에 오도록
    width = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
    rot = math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0]))
    a = math.radians(rot)
    ux, uy = math.cos(a), math.sin(a)
    nx, ny = uy, -ux  # 앞쪽 (몸통 반대편)
    depth = max(abs((x - p0[0]) * nx + (y - p0[1]) * ny) for x, y in pts)
    bottom, height = b["bottom"], b["height"]
    base = b["kind"] in ("base_cabinet", "island")
    plinth = g["plinth_height_mm"] if base and bottom == 0 else 0.0
    buf = _MeshBuf()
    parts: list[dict[str, Any]] = []
    mid = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)

    def at(u: float, v: float) -> tuple[float, float]:  # u: 앞면 따라, v: 앞에서 안쪽으로
        return (mid[0] + ux * u - nx * v, mid[1] + uy * u - ny * v)

    door_t = 18.0
    body_d = depth - door_t
    bx, by = at(0, door_t + body_d / 2)
    body_h = height - plinth
    _box(buf, (bx, by, bottom + plinth + body_h / 2), (width, body_d, body_h), rot, "_core")
    parts.append(
        {"part": "body", "width": round(width, 3), "depth": round(body_d, 3), "height": round(body_h, 3)}
    )
    if plinth:
        inset = g["plinth_inset_mm"]
        px, py = at(0, inset + (depth - inset) / 2)
        _box(buf, (px, py, plinth / 2), (width, depth - inset, plinth), rot, "_core")
        parts.append({"part": "plinth", "height": plinth})
    n = b.get("door_count")
    n = max(1, round(width / 450)) if n is None else int(n)  # 0 = 문짝 없음 (선반)
    gap = g["door_gap_mm"]
    dw = (width - gap * (n - 1)) / n if n else 0.0
    for i in range(n):
        u = -width / 2 + dw / 2 + i * (dw + gap)
        dx, dy = at(u, door_t / 2)
        _box(buf, (dx, dy, bottom + plinth + body_h / 2), (dw, door_t, body_h), rot, b["finish"])
        parts.append({"part": "door", "width": round(dw, 3)})
    if base:
        ct, oh = g["countertop_mm"], g["countertop_overhang_mm"]
        tx, ty = at(0, (depth - oh) / 2)
        top = bottom + height + ct
        _box(
            buf,
            (tx, ty, bottom + height + ct / 2),
            (width, depth + oh, ct),
            rot,
            b.get("countertop_finish") or b["finish"],
        )
        parts.append({"part": "countertop", "top": round(top, 3), "thickness": ct})
    return buf.item(
        b["id"],
        "Builtins",
        label=b["label"],
        kind=b["kind"],
        parts=parts,
        door_gap=gap,
        width=round(width, 3),
    )


def _resolve_asset(
    f: dict[str, Any], library: Library | None, mode: Mode, warnings: list[dict[str, Any]]
) -> Resolved | None:
    """가구의 라이브러리 에셋. 쓸 수 없으면 None(회색 상자) + SCENE-010 (FR-15)."""
    if library is None:
        return None
    code, who = f.get("asset_code"), f.get("label") or f["id"]
    if not code:
        warnings.append(
            _warn("SCENE-010", f"{who}: 아직 에셋을 고르지 않아 회색 상자로 놓았습니다.", f["id"])
        )
        return None
    if code not in library:
        warnings.append(
            _warn("SCENE-010", f"{who}: 에셋 {code}가 라이브러리에 없어 회색 상자로 놓았습니다.", f["id"])
        )
        return None
    res = library.resolve(code, f.get("variant"))
    warnings.extend({**n.to_dict(), "ref": f["id"]} for n in res.notices)
    # 폐기된 에셋은 이미 고른 옛 장면을 다시 만들 수 있게 계속 쓴다
    usable = ("approved", "retired") if mode == "final" else ("approved", "retired", "draft")
    if res.kind != "furniture" or res.size_mm is None or "model" not in res.files:
        reason = "가구가 아니어서"
    elif res.status not in usable:
        reason = "아직 승인되지 않아"
    elif not res.files["model"].is_file():
        reason = "3D 파일이 없어"
    else:
        return res
    warnings.append(_warn("SCENE-010", f"{who}: 에셋 {code}가 {reason} 회색 상자로 놓았습니다.", f["id"]))
    return None


def _furniture(
    f: dict[str, Any],
    rooms: dict[str, dict[str, Any]],
    defaults: dict[str, Any],
    res: Resolved | None,
    mode: Mode,
) -> tuple[AssetItem | MeshItem, tuple[float, float, float]]:
    """가구 하나: 라이브러리 모델(FR-12~14) 또는 도면 크기의 회색 상자(FR-15). 크기(mm)도 돌려준다."""
    size = res.size_mm if res and res.size_mm else tuple(f.get("size") or (500, 500, 500))
    w, d, h = size
    x, y, z = f["position"]
    if f.get("mount") == "ceiling":  # 윗면을 천장에 (FR-15b)
        ch = (
            rooms[f["room_id"]]["ceiling_height"] if f.get("room_id") in rooms else defaults["ceiling_height"]
        )
        z = ch - h
    location, rotation = (m(x), m(y), m(z)), f.get("rotation", 0.0)
    if res is not None:
        low = res.files.get("model_lowpoly")
        path = low if mode == "preview" and low is not None and low.is_file() else res.files["model"]
        # 기본 색상은 사진에서 나온 원래 색 그대로, 다른 색상만 재질을 바꾼다
        recolor = not res.is_default_variant and res.color_hex is not None
        item = AssetItem(
            name=f["id"],
            code=res.code,
            file=path.resolve().as_posix(),
            location=location,
            rotation_z=rotation,
            size=(m(w), m(d), m(h)),
            label=f.get("label") or res.name_ko,
            variant=res.variant,
            material_slot=res.material_slot if recolor else None,
            color_hex=res.color_hex if recolor else None,
        )
        return item, size
    buf = _MeshBuf()
    _box(buf, (0, 0, h / 2), (w, d, h), 0.0, "_furniture")
    box = buf.item(
        f["id"],
        "Furniture",
        label=f.get("label", ""),
        location=location,
        rotation_z=rotation,
        asset_code=f.get("asset_code"),
        placeholder=True,
    )
    return box, size


# --- 가구 겹침 (SCENE-020) -----------------------------------------------------------


@dataclass
class _Placed:
    id: str
    name: str
    poly: Polygon
    z: tuple[float, float]
    category: str


def _placed(
    f: dict[str, Any], item: AssetItem | MeshItem, size: tuple[float, float, float], res: Resolved | None
) -> _Placed:
    loc = item.location if isinstance(item, AssetItem) else item.props["location"]
    a = math.radians(f.get("rotation", 0.0))
    c, s = math.cos(a), math.sin(a)
    x, y = f["position"][:2]
    hw, hd = size[0] / 2, size[1] / 2
    poly = Polygon(
        [
            (x + dx * c - dy * s, y + dx * s + dy * c)
            for dx, dy in ((-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd))
        ]
    )
    z0 = loc[2] * 1000
    name = f.get("label") or (res.name_ko if res else f["id"])
    return _Placed(f["id"], name, poly, (z0, z0 + size[2]), (res.category if res else None) or "")


def _core(poly: Polygon, depth: float) -> Polygon:
    """가장자리에서 depth만큼 안쪽 부분. 얇은 물건은 가운데 절반만 남긴다."""
    p = list(poly.exterior.coords)
    thin = min(math.dist(p[0], p[1]), math.dist(p[1], p[2]))
    return poly.buffer(-min(depth, thin / 4), join_style="mitre")


def _overlaps(
    placed: list[_Placed], walls: list[dict[str, Any]], conf: dict[str, Any]
) -> list[dict[str, Any]]:
    """가구가 벽·다른 가구와 허용값(50mm) 넘게 겹치면 가구 쌍마다 경고 1건."""

    def is_kind(p: _Placed, group: str) -> bool:
        g = conf[group]
        return p.category in g["categories"] or any(w in p.name for w in g["words"])

    def tucked(a: _Placed, b: _Placed) -> bool:  # 식탁 밑에 넣은 의자는 정상
        return (is_kind(a, "seat") and is_kind(b, "table")) or (is_kind(b, "seat") and is_kind(a, "table"))

    tol = conf["tolerance_mm"]
    out = []
    wall_polys = [(w["id"], Polygon(w["outline"]), w["height"]) for w in walls]
    for i, a in enumerate(placed):
        core = _core(a.poly, tol)
        for wid, wp, wh in wall_polys:
            if a.z[0] < wh and core.intersection(wp).area > 1.0:
                out.append(
                    _warn("SCENE-020", f"{a.name}({a.id})이(가) 벽 {wid}과 {tol}mm 넘게 겹칩니다.", a.id)
                )
        for b in placed[i + 1 :]:
            if min(a.z[1], b.z[1]) - max(a.z[0], b.z[0]) <= 1.0 or tucked(a, b):
                continue
            if core.intersection(b.poly).area > 1.0 and _core(b.poly, tol).intersection(a.poly).area > 1.0:
                text = f"{a.name}({a.id})과 {b.name}({b.id})이(가) {tol}mm 넘게 겹칩니다."
                out.append(_warn("SCENE-020", text, a.id))
    return out


def camera_transform(c: dict[str, Any]) -> CameraItem:
    """카메라 위치·회전·시프트 (FR-20). 수직 보정이면 수평으로 두고 shift_y로 목표를 화면에 넣는다."""
    px, py, pz = c["position"]
    tx, ty, tz = c["target"]
    dx, dy, dz = tx - px, ty - py, tz - pz
    dist = math.hypot(dx, dy) or 1.0
    yaw = math.degrees(math.atan2(dy, dx)) - 90.0
    lens = c["lens_mm"]
    if c.get("vertical_correction", True):
        rot = (90.0, 0.0, yaw)
        shift_y = round(dz / dist * lens / SENSOR_MM, 6)
    else:
        pitch = math.degrees(math.atan2(dz, dist))
        rot = (90.0 + pitch, 0.0, yaw)
        shift_y = 0.0
    return CameraItem(
        name=c["id"],
        label=c.get("name", ""),
        location=(m(px), m(py), m(pz)),
        rotation=(round(rot[0], 6), round(rot[1], 6), round(_norm(rot[2]), 6)),
        lens_mm=lens,
        shift_x=0.0,
        shift_y=shift_y,
    )


_camera = camera_transform


def _norm(a: float) -> float:
    a = (a + 180.0) % 360.0 - 180.0
    return 180.0 if a == -180.0 else a


def _placed_builtin(b: dict[str, Any]) -> _Placed:
    return _Placed(b["id"], b["label"], Polygon(b["outline"]), (b["bottom"], b["bottom"] + b["height"]), "")


def _camera_warnings(
    cameras: list[dict[str, Any]],
    rooms: dict[str, Polygon],
    walls: dict[str, Polygon],
    solids: list[_Placed],
) -> list[dict[str, Any]]:
    """벽·가구 안이나 실 밖에 있는 시점 경고 (SCENE-021). 그대로 렌더하면 화면이 막힌다."""
    out = []
    for c in cameras:
        pt, z = Point(c["position"][:2]), c["position"][2]
        who = f"시점 {c['name']}({c['id']})"
        inside = next((s for s in solids if s.z[0] < z < s.z[1] and s.poly.contains(pt)), None)
        if any(p.contains(pt) for p in walls.values()):
            out.append(_warn("SCENE-021", f"{who}이(가) 벽 안에 있습니다.", c["id"]))
        elif rooms and not any(p.buffer(1).contains(pt) for p in rooms.values()):
            out.append(_warn("SCENE-021", f"{who}이(가) 실 밖에 있습니다.", c["id"]))
        elif inside is not None:
            what = f"{inside.name}({inside.id})" if inside.name != inside.id else inside.id
            out.append(_warn("SCENE-021", f"{who}이(가) 가구 {what} 안에 있습니다.", c["id"]))
    return out


# --- 조명 (FR-15c, FR-19) -------------------------------------------------------------


@dataclass
class _Window:
    """바깥을 보는 창 (mm). heading은 바깥쪽 방향 각도 (도, X축 기준 반시계)."""

    id: str
    center: Vec3
    width: float
    height: float
    thickness: float
    heading: float


def _outside_windows(
    openings: list[dict[str, Any]], walls: dict[str, Polygon], rooms: dict[str, Polygon], default_t: float
) -> list[_Window]:
    """한쪽만 실에 닿은 창. 실과 실 사이의 창(거실↔발코니)에는 햇빛 광원을 두지 않는다."""
    out = []
    for o in openings:
        if o["type"] != "window":
            continue
        cx, cy = o["center"]
        t = _thickness(walls.get(o["wall_id"]), (cx, cy), o["rotation"], default_t)
        sides = []
        for heading in (o["rotation"] + 90.0, o["rotation"] - 90.0):
            a = math.radians(heading)
            reach = t / 2 + 150
            pt = Point(cx + math.cos(a) * reach, cy + math.sin(a) * reach)
            sides.append((heading, any(p.contains(pt) for p in rooms.values())))
        if sides[0][1] == sides[1][1]:
            continue
        heading = next(h for h, inside in sides if not inside)
        h = o["head_height"] - o["sill_height"]
        z = (o["head_height"] + o["sill_height"]) / 2
        out.append(_Window(o["id"], (cx, cy, z), o["width"], h, t, heading))
    return out


def _sun_side(openings: list[dict[str, Any]], rooms: dict[str, Polygon], windows: list[_Window]) -> float:
    """햇빛이 들어올 쪽: 가장 넓은 실의 가장 큰 창 바깥쪽 (발코니를 건너 드는 햇빛 포함). 없으면 가장 큰 바깥 창."""
    main = max(rooms.values(), key=lambda p: p.area)
    best: tuple[float, str, float] | None = None
    for o in openings:
        for heading in (o["rotation"] + 90.0, o["rotation"] - 90.0):
            a = math.radians(heading + 180.0)
            pt = Point(o["center"][0] + math.cos(a) * 300, o["center"][1] + math.sin(a) * 300)
            if o["type"] == "window" and main.contains(pt):
                size = o["width"] * (o["head_height"] - o["sill_height"])
                best = max(best or (0.0, "", 0.0), (size, o["id"], heading))
    if best is not None:
        return best[2]
    biggest = max(windows, key=lambda w: (w.width * w.height, w.id), default=None)
    return biggest.heading if biggest else -90.0


def _sun_and_sky(side: float, look: dict[str, Any]) -> tuple[LightItem, dict[str, Any]]:
    """해와 하늘. 도면에서 방위를 읽지 않으므로 해는 side(바깥쪽 각도)에서 비스듬히 비춘다."""
    azimuth = _norm(side + look["sun_offset_deg"])
    elevation = look["sun_elevation_deg"]
    sun = LightItem(
        "SUN",
        "sun",
        (0.0, 0.0, 10.0),
        (look["sun_angle_deg"], 0.0),
        look["sun_w_m2"],
        look["sun_temp_k"],
        rotation=(90.0 - elevation, 0.0, round(_norm(azimuth + 90.0), 6)),
    )
    lighting = {
        "sky_strength": look["sky_strength"],
        "sun_elevation_deg": elevation,
        "sun_azimuth_deg": round(azimuth, 6),
        "exposure": look["exposure"],
        "white_balance_k": look["white_balance_k"],
        "look": look["look"],
    }
    return sun, lighting


def _window_lights(windows: list[_Window], look: dict[str, Any]) -> list[LightItem]:
    """창마다 창 크기의 면광원 하나 (실내 쪽 벽면에서 안을 비춤)."""
    out = []
    for w in windows:
        a = math.radians(w.heading + 180.0)
        reach = w.thickness / 2 + 20
        x, y, z = w.center
        area_m2 = w.width * w.height / 1e6
        out.append(
            LightItem(
                f"{w.id}_light",
                "area_rect",
                (m(x + math.cos(a) * reach), m(y + math.sin(a) * reach), m(z)),
                (m(w.width), m(w.height)),
                round(look["window_w_m2"] * area_m2, 3),
                look["window_temp_k"],
                rotation=(90.0, 0.0, round(_norm(w.heading + 90.0), 6)),
                visible=False,
            )
        )
    return out


#: 장면 명세 조명 종류 → 광원 모양. 그 밖은 사각 면광원
_LAMP_SHAPE = {
    "pendant": "point",
    "wall_light": "point",
    "downlight": "area_disk",
    "line_light": "area_rect",
    "cove_light": "area_rect",
}


def _lights(data: dict[str, Any], lp: dict[str, Any], look: dict[str, Any]) -> list[LightItem]:
    """장면 명세 조명 → 광원 (FR-15c). 조명이 없는 실에는 천장 면광원을 하나 둔다.

    도면 조명이 적게 읽힌 실도 어둡지 않게, 실마다 바닥 1㎡당 `room_w_m2`까지 밝기를 올린다.
    """
    scale, force_k = look["lamp_scale"], look.get("lamp_temp_k")
    rooms = [(r, Polygon(r["outline"])) for r in data["rooms"]]
    lamps = data.get("lights", [])

    def room_of(lamp: dict[str, Any]) -> str | None:
        pt = Point(lamp["position"][:2])
        return next((r["id"] for r, p in rooms if p.contains(pt)), None)

    def kelvin(k: float | None) -> int:
        """조명 색온도. 낮에는 눈이 적응하듯 흰색 기준 쪽으로 당긴다 (역색온도에서 섞음)."""
        if force_k:
            return int(force_k)
        k, a = k or lp["default_temp_k"], look.get("lamp_adapt", 0.0)
        return round(1 / ((1 - a) / k + a / look["white_balance_k"]))

    def watt(lamp: dict[str, Any]) -> float:
        if lamp["kind"] == "cove_light":
            return lp["cove_light_w_m"] * m(max(lamp.get("size_mm") or (1000, 0)))
        return lp.get(lamp["kind"], lp["ceiling_light"])

    where = {lamp["id"]: room_of(lamp) for lamp in lamps}
    total: dict[str | None, float] = {}
    for lamp in lamps:
        rid = where[lamp["id"]]
        if lamp["kind"] != "cove_light":  # 간접조명은 바닥을 직접 비추지 않아 실 밝기 계산에서 뺌
            total[rid] = total.get(rid, 0.0) + watt(lamp)
    boost = {
        r["id"]: max(1.0, lp["room_w_m2"] * p.area / 1e6 / total[r["id"]])
        for r, p in rooms
        if total.get(r["id"])
    }
    out = []
    for lamp in lamps:
        x, y, z = lamp["position"]
        sx, sy = lamp.get("size_mm") or (100, 100)
        kind = lamp["kind"]
        k = kelvin(lamp.get("color_temp_k"))
        drop = {"pendant": lp["pendant_drop_mm"], "wall_light": 0, "cove_light": 0}.get(kind, 5)
        cove = kind == "cove_light"
        energy = round(watt(lamp) * (1.0 if cove else boost.get(where[lamp["id"]], 1.0)) * scale, 3)
        shape = _LAMP_SHAPE.get(kind, "area_square")
        out.append(
            LightItem(
                lamp["id"],
                shape,
                (m(x), m(y), m(z - drop)),
                (m(sx), m(sy)),
                energy,
                k,
                # 간접조명은 위를 비춘다 (X축으로 뒤집은 뒤 길이 방향으로 돌림)
                rotation=(180.0 if cove else 0.0, 0.0, float(lamp.get("rotation") or 0.0)),
            )
        )
    for r, p in rooms:
        if total.get(r["id"]):
            continue
        c = p.representative_point()
        side = m(math.sqrt(p.area) / 3)
        out.append(
            LightItem(
                f"{r['id']}_light",
                "area_square",
                (m(c.x), m(c.y), m(r["ceiling_height"] - 10)),
                (side, side),
                round(lp["room_w_m2"] * p.area / 1e6 * scale, 3),
                kelvin(None),
                visible=False,  # 도면에 없는 기구라 모양은 보이지 않게
            )
        )
    return out


def _material(
    key: str, pr: dict[str, Any], library: Library | None, mode: Mode, warnings: list[dict[str, Any]]
) -> MaterialSpec:
    """재질 키 → 재질. 라이브러리 마감재는 이미지와 실제 무늬 크기(FR-16), 페인트는 단색(FR-17)."""
    pv = pr["preview"]
    internal = {
        "_core": "core",
        "_glass": "glass",
        "_frame": "frame",
        "_door_leaf": "door_leaf",
        "_furniture": "furniture",
    }
    if key in internal:
        return MaterialSpec(key, "internal", pv[internal[key]], 0.5, key == "_glass")
    if key.startswith("#"):
        return MaterialSpec(key, "color", key.upper(), pr["gloss"]["matte"])
    if library is not None:
        spec = _library_material(key, pr, library, mode)
        if spec is not None:
            return spec
        warnings.append(
            _warn("SCENE-011", f"마감재 {key}가 라이브러리에 없거나 승인 전이라 기본 색으로 칠했습니다.", key)
        )
    prefix = key.split("-")[0]
    color = pv["by_prefix"].get(prefix)
    if color is None:  # 모르는 코드는 코드에서 정한 옅은 색 (같은 코드 = 같은 색)
        hsh = hashlib.sha256(key.encode()).digest()
        color = "#" + "".join(f"{200 + v % 50:02X}" for v in hsh[:3])
    return MaterialSpec(key, "finish", color, 0.5)


def _library_material(key: str, pr: dict[str, Any], library: Library, mode: Mode) -> MaterialSpec | None:
    if key not in library:
        return None
    r = library.resolve(key)
    if r.status == "rejected" or (mode == "final" and r.status == "draft"):
        return None
    if r.paint:
        return MaterialSpec(key, "paint", r.paint["color_hex"], pr["gloss"][r.paint["gloss"]])
    if not r.finish or "basecolor" not in r.files or not r.files["basecolor"].is_file():
        return None
    from PIL import Image

    with Image.open(r.files["basecolor"]) as im:
        avg = im.convert("RGB").resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
    return MaterialSpec(
        key,
        "finish",
        "#" + "".join(f"{v:02X}" for v in avg),
        pr["gloss"][r.finish["gloss"]],
        textures={
            k: r.files[k].resolve().as_posix()
            for k in ("basecolor", "normal", "roughness")
            if k in r.files and r.files[k].is_file()
        },
        tile_m=(m(r.finish["tile_width"]), m(r.finish["tile_height"])),
    )


def write_plan(plan: BuildPlan, path: Path) -> Path:
    """계획 JSON을 쓴다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(plan.to_json(), encoding="utf-8")
    return path
