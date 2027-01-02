"""붙박이 (FR-13a), 이동 가구·위생도기 (FR-13), 에어컨 (FR-14).

- 붙박이: `builtin`(FUR) 닫힌 외곽 안에 대각선 한 줄 / X, 또는 숨은선 외곽. 기호 없는 외곽은 이동 가구로 넘김
- 가구: 블록은 블록 외곽 1개 = 1개, 블록이 아닌 선은 50mm 이내끼리 묶어 최소 외접 사각형
- 이름·치수 문자: 가구 외곽 600mm 이내 `label_text` 문자 중 가장 가까운 가구에 붙임
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from shapely.geometry import LineString, MultiPoint, MultiPolygon, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
from shapely.strtree import STRtree

from interior3d.common.warnings import Notices
from interior3d.plan_parser.layer_map import LayerMap
from interior3d.plan_parser.linework import (
    SIDE_COVER,
    Frame,
    Rect,
    cells,
    dominant_angle,
    rect_with_size,
    turn,
)
from interior3d.plan_parser.reader import InsertRec, PolyRec, Seg, SpaceData, TextRec

Pt = tuple[float, float]
TEXT_REACH = 600.0  # 가구 외곽에서 문자까지 (FR-13)
GROUP_GAP = 50.0  # 블록이 아닌 가구 선 묶음
WALL_BACK_MM = 100.0  # 가구가 벽에 등을 댄 것으로 보는 거리
MIN_FURNITURE_AREA = 50_000.0  # 0.05㎡
CORNER_TOL = 50.0  # 대각선 끝점과 외곽 꼭짓점
SIZE_TOL = 0.10  # 치수 문자 vs 외곽 (PLAN-053)
AIRCON_TOL = 60.0
MIN_CELL = 150.0  # 대각선 칸의 최소 변
UPPER_DEPTH = (200.0, 450.0)  # 상부장 깊이: 벽면에서 숨은선까지
BASE_DEPTH = (450.0, 750.0)  # 작업대 깊이: 벽면에서 앞선까지
MIN_CABINET_RUN = 500.0
SPEC_TOL = 0.03  # 제품 사양 문자 vs 외곽 크기
COLD_APPLIANCES = ("냉장고", "냉동고", "김치")
WHOLE_RATIO = 0.85  # 붙은 칸들이 외접 사각형의 이만큼을 채우면 가구 하나
TV_NAME = re.compile(r"tv(?!장)|티비|텔레비전", re.I)
TV_DEPTH = 150.0  # 이보다 얇은 사각형만 TV 화면으로 봄
TV_MIN_W = 600.0
FURNITURE_ROLES = ("furniture", "sanitary", "builtin")
#: 블록 이름이 제품명처럼 보이는가 (영문·숫자, 자동 이름 제외)
PRODUCT_BLOCK = re.compile(r"^(?![A*]\$|\*U|\*D|_)[A-Za-z0-9][A-Za-z0-9\-_. ]{1,30}$")
#: 붙박이 종류 문자 (FR-13a). 레이어 대응표 [builtin_labels]가 있으면 그것을 씀
DEFAULT_BUILTIN_LABELS = {
    "하부장": "base_cabinet",
    "상부장": "wall_cabinet",
    "키큰장": "tall_cabinet",
    "신발장": "tall_cabinet",
    "냉장고장": "tall_cabinet",
    "붙박이장": "wardrobe",
    "옷장": "wardrobe",
    "아일랜드": "island",
    "선반": "shelf",
}


def is_hidden(linetype: str) -> bool:
    """숨은선 계열 선 종류인가."""
    lt = linetype.upper()
    return "HIDDEN" in lt or "DASH" in lt


@dataclass
class Item:
    """가구 후보 (블록 또는 선 묶음)."""

    rect: list[Pt]
    rotation: float  # W 방향 (도)
    width: float
    depth: float
    role: str
    layer: str
    handle: str
    block_name: str | None = None
    guess: str = ""  # 문자가 없을 때 쓸, 기호로 알아낸 이름
    texts: list[TextRec] = field(default_factory=list)

    @property
    def center(self) -> Pt:
        xs, ys = [p[0] for p in self.rect], [p[1] for p in self.rect]
        return (sum(xs) / 4, sum(ys) / 4)

    @property
    def poly(self) -> Polygon:
        return Polygon(self.rect)


def _rect_dims(rect: list[Pt], prefer_angle: float | None = None) -> tuple[float, float, float]:
    """사각형 → (W 방향 각도, W, D). prefer_angle이 있으면 그 방향에 가까운 변이 W, 없으면 긴 변."""
    e1 = (rect[1][0] - rect[0][0], rect[1][1] - rect[0][1])
    e2 = (rect[2][0] - rect[1][0], rect[2][1] - rect[1][1])
    l1, l2 = math.hypot(*e1), math.hypot(*e2)
    a1 = math.degrees(math.atan2(e1[1], e1[0]))
    a2 = math.degrees(math.atan2(e2[1], e2[0]))
    if prefer_angle is not None:
        d1 = abs((a1 - prefer_angle + 90) % 180 - 90)
        d2 = abs((a2 - prefer_angle + 90) % 180 - 90)
        return (prefer_angle, l1, l2) if d1 <= d2 else (prefer_angle, l2, l1)
    ang, w, d = (a1, l1, l2) if l1 >= l2 - 0.01 else (a2, l2, l1)
    ang = (ang + 90) % 180 - 90  # (-90, 90]
    if ang <= -90 + 1e-6:
        ang += 180
    return ang, w, d


def _norm_rot(a: float) -> float:
    """(-180, 180]."""
    a = (a + 180.0) % 360.0 - 180.0
    if a <= -180.0 + 1e-9:
        a += 360.0
    return round(a + 0.0, 3)


# ---------------------------------------------------------------- 붙박이


@dataclass
class BuiltinFound:
    outline: Polygon
    symbol: str
    kind: str
    label: str
    handles: set[str]
    texts: list[TextRec] = field(default_factory=list)


def _diagonals(poly: PolyRec, segs: list[Seg]) -> int:
    pts = poly.points
    if len(pts) != 4:
        g = Polygon(pts).minimum_rotated_rectangle
        pts = list(g.exterior.coords)[:-1]
    found = 0
    for s in segs:
        if s.handle == poly.handle:
            continue
        ia = [i for i, p in enumerate(pts) if math.dist(p, s.a) <= CORNER_TOL]
        ib = [i for i, p in enumerate(pts) if math.dist(p, s.b) <= CORNER_TOL]
        if any((i - j) % 4 == 2 for i in ia for j in ib):
            found += 1
    return min(found, 2)


def find_builtins(
    space: SpaceData,
    texts: list[TextRec],
    layer_map: LayerMap,
    notices: Notices,
    walls: Polygon | MultiPolygon | None = None,
) -> tuple[list[BuiltinFound], set[str], set[int]]:
    """FUR 닫힌 외곽 중 기호(대각선·X·숨은선)가 있는 것 = 붙박이. (붙박이, 쓴 핸들, 쓴 문자 번호)."""
    labels: dict[str, str] = layer_map.data.get("builtin_labels", DEFAULT_BUILTIN_LABELS)
    segs = [s for s in space.segments if s.role == "builtin" and not s.in_block]
    seg_tree = STRtree([LineString([s.a, s.b]) for s in segs]) if segs else None
    out: list[BuiltinFound] = []
    used: set[str] = set()
    used_texts: set[int] = set()
    for p in space.polys:
        if p.role != "builtin" or p.in_block or p.hatch or len(p.points) < 4:
            continue
        g = Polygon(p.points).buffer(0)
        if g.is_empty or g.area < MIN_FURNITURE_AREA:
            continue
        if is_hidden(p.linetype):
            symbol = "hidden_outline"
        else:
            near = [segs[int(i)] for i in seg_tree.query(g.buffer(CORNER_TOL))] if seg_tree else []
            n = _diagonals(p, near)
            symbol = {1: "single_diagonal", 2: "cross"}.get(n, "none")
        if symbol == "none":
            continue
        kind = layer_map.builtin_symbols.get(symbol)
        label = ""
        best = None
        for i, t in enumerate(texts):
            d = g.distance(Point(t.pos))
            if d > TEXT_REACH:
                continue
            for word, k in labels.items():
                if word in t.text and (best is None or d < best[0]):
                    best = (d, i, word, k)
        if best is not None:
            _, i, label, kind = best
            used_texts.add(i)
        if kind is None:
            kind = "wardrobe"
            notices.add(
                "PLAN-060", "warn", "붙박이의 종류를 정하지 못해 붙박이장으로 처리했습니다.", p.handle
            )
        diag_handles = {s.handle for s in segs if g.buffer(CORNER_TOL).contains(LineString([s.a, s.b]))}
        hs = {p.handle} | diag_handles
        used |= hs
        out.append(BuiltinFound(orient(g, sign=1.0), symbol, kind, label or _KIND_KO[kind], hs))
    loose = [s for s in segs if s.handle not in used and s.length > 0]
    _open_line_builtins(loose, space, texts, labels, layer_map, walls, out, used, used_texts)
    return out, used, used_texts


def _open_line_builtins(
    segs: list[Seg],
    space: SpaceData,
    texts: list[TextRec],
    labels: dict[str, str],
    layer_map: LayerMap,
    walls: Polygon | MultiPolygon | None,
    out: list[BuiltinFound],
    used: set[str],
    used_texts: set[int],
) -> None:
    """낱개 선으로 그린 붙박이: 대각선 칸, 벽 앞 숨은선(상부장), 그 아래 작업대(하부장)."""
    if not segs:
        return
    ang = dominant_angle((s.a, s.b) for s in segs)
    own = Frame([(s.a, s.b) for s in segs], ang)
    # 벽에 붙은 변은 따로 그리지 않으므로 벽 선도 변으로 인정한다
    around = Frame([(s.a, s.b) for s in space.segments if s.role in ("builtin", "wall", "partition")], ang)
    diag: dict[Rect, set[int]] = {}
    for s in segs:
        a, b = turn(s.a, -ang), turn(s.b, -ang)
        w, h = abs(a[0] - b[0]), abs(a[1] - b[1])
        if min(w, h) < MIN_CELL:
            continue
        r = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        drawn = around.coverage(r)
        open_sides = [k for k, c in enumerate(drawn) if c < SIDE_COVER]
        if len(open_sides) > 1 or sum(c >= SIDE_COVER for c in own.coverage(r)) < 2:
            continue
        # 한 변이 없으면 그 변이 벽에 붙어 있어야 한다
        if open_sides and not _near_wall(r, open_sides[0], ang, walls):
            continue
        key = next((k for k in diag if max(abs(x - y) for x, y in zip(k, r, strict=True)) <= CORNER_TOL), r)
        diag.setdefault(key, set()).add(1 if (b[0] - a[0]) * (b[1] - a[1]) > 0 else -1)

    def claim(g: Polygon) -> set[str]:
        zone = g.buffer(CORNER_TOL)
        hs = {s.handle for s in segs if zone.contains(LineString([s.a, s.b]))}
        used.update(hs)
        return hs

    for r, dirs in sorted(diag.items()):
        g = Polygon(own.corners(r))
        inside = [(i, t) for i, t in enumerate(texts) if g.buffer(CORNER_TOL).contains(Point(t.pos))]
        if any(_parse_dims(t.text, layer_map)[0] for _, t in inside):
            continue  # 치수가 적힌 X 표시 상자는 가전·이동 가구 (도면 1 복합기)
        symbol = "cross" if len(dirs) == 2 else "single_diagonal"
        kind, label = layer_map.builtin_symbols.get(symbol) or "wardrobe", ""
        for i, t in inside:
            word = next((w for w in labels if w in t.text), None)
            if word:
                kind, label = labels[word], word
                used_texts.add(i)
                break
        out.append(BuiltinFound(orient(g, sign=1.0), symbol, kind, label or _KIND_KO[kind], claim(g)))
    if walls is None or walls.is_empty:
        return
    solid = Frame([], ang)
    bases: list[Polygon] = []
    uppers: list[tuple[Polygon, list[Pt], tuple[int, int]]] = []
    for a, b in _joined(Frame([(s.a, s.b) for s in segs if is_hidden(s.linetype)], ang)):
        side = _wall_side(a, b, ang, walls, UPPER_DEPTH)
        if side is None or math.dist(a, b) < MIN_CABINET_RUN:
            continue
        r, normal = side
        g = Polygon(solid.corners(r)).difference(walls)
        for u, _, _ in uppers:
            g = g.difference(u)
        g = _largest(g)
        if g.area >= MIN_FURNITURE_AREA:
            uppers.append((g, [a, b], normal))
    fronts = _joined(Frame([(s.a, s.b) for s in segs if not is_hidden(s.linetype)], ang))
    for _, (ua, ub), normal in uppers:
        axis = 0 if normal[0] == 0 else 1
        lo, hi = sorted((ua[axis], ub[axis]))
        best = None
        for a, b in fronts:
            if abs(a[axis] - b[axis]) < 1.0:
                continue
            side = _wall_side(a, b, ang, walls, BASE_DEPTH)
            if side is None or side[1] != normal:
                continue
            f0, f1 = sorted((a[axis], b[axis]))
            overlap = min(hi, f1) - max(lo, f0)
            if overlap >= 0.5 * (hi - lo) and (best is None or overlap > best[0]):
                best = (overlap, side[0])
        if best is None:
            continue
        g = Polygon(solid.corners(_to_side_walls(best[1], axis, ang, walls))).difference(walls)
        blocks = [
            Polygon(i.outline) for i in space.inserts if i.role == "builtin" and not i.in_block and i.outline
        ]
        tall = [q for q in blocks if min(_rect_dims(list(q.exterior.coords)[:4])[1:]) >= BASE_DEPTH[0]]
        for other in [*bases, *(b.outline for b in out), *tall]:
            g = g.difference(other.buffer(1.0 if other not in tall else 80.0, join_style="mitre"))
        g = _largest(g)
        if g.area >= MIN_FURNITURE_AREA:
            bases.append(g)
    for g, kind, symbol in [
        *((g, "base_cabinet", "none") for g in bases),
        *((g, "wall_cabinet", "hidden_outline") for g, _, _ in uppers),
    ]:
        out.append(BuiltinFound(orient(g, sign=1.0), symbol, kind, _KIND_KO[kind], claim(g)))


def _largest(g) -> Polygon:
    parts = [g] if isinstance(g, Polygon) else [x for x in getattr(g, "geoms", []) if isinstance(x, Polygon)]
    return max(parts, key=lambda x: x.area, default=Polygon())


def _near_wall(r: Rect, side: int, ang: float, walls: Polygon | MultiPolygon | None) -> bool:
    if walls is None or walls.is_empty:
        return False
    x, y = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
    mid = [(x, r[1]), (x, r[3]), (r[0], y), (r[2], y)][side]
    return walls.distance(Point(turn(mid, ang))) <= MIN_CELL


def _joined(frame: Frame) -> list[tuple[Pt, Pt]]:
    """같은 줄에서 이어지는 선을 하나로 (돌린 좌표계)."""
    out: list[tuple[Pt, Pt]] = []
    for axis, items in ((0, frame.h), (1, frame.v)):
        rows = sorted((round(a[1 - axis]), min(a[axis], b[axis]), max(a[axis], b[axis])) for a, b in items)
        runs: list[list[float]] = []
        for off, lo, hi in rows:
            same = [r for r in runs if abs(r[0] - off) <= 2 and lo <= r[2] + 10 and hi >= r[1] - 10]
            if same:
                same[0][1], same[0][2] = min(same[0][1], lo), max(same[0][2], hi)
            else:
                runs.append([off, lo, hi])
        for off, lo, hi in runs:
            out.append(((lo, off), (hi, off)) if axis == 0 else ((off, lo), (off, hi)))
    return out


def _wall_side(
    a: Pt, b: Pt, ang: float, walls: Polygon | MultiPolygon, depth: tuple[float, float]
) -> tuple[Rect, tuple[int, int]] | None:
    """선과 나란한 벽면이 depth 범위 거리에 있으면 (선~벽 사각형, 벽 쪽 방향)."""
    horizontal = abs(a[1] - b[1]) < abs(a[0] - b[0])
    for sign in (1, -1):
        n = (0, sign) if horizontal else (sign, 0)
        dists = []
        for k in (0.1, 0.3, 0.5, 0.7, 0.9):
            p = (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
            q = (p[0] + n[0] * depth[1], p[1] + n[1] * depth[1])
            hit = LineString([turn(p, ang), turn(q, ang)]).intersection(walls)
            if hit.is_empty:
                break
            dists.append(hit.distance(Point(turn(p, ang))))
        if len(dists) < 5 or max(dists) - min(dists) > 30.0 or min(dists) < depth[0]:
            continue
        d = min(dists)
        xs = sorted((a[0], b[0], a[0] + n[0] * d, b[0] + n[0] * d))
        ys = sorted((a[1], b[1], a[1] + n[1] * d, b[1] + n[1] * d))
        return (xs[0], ys[0], xs[-1], ys[-1]), n
    return None


def _to_side_walls(r: Rect, axis: int, ang: float, walls: Polygon | MultiPolygon) -> Rect:
    """ㄱ자 작업대의 구석: 앞선이 끝난 뒤에도 옆 벽까지 이어진 부분을 더한다."""
    out = list(r)
    mid = (r[1 - axis] + r[3 - axis]) / 2
    for i, sign in ((axis, -1), (axis + 2, 1)):
        p, q = [0.0, 0.0], [0.0, 0.0]
        p[axis], p[1 - axis] = r[i], mid
        q[axis], q[1 - axis] = r[i] + sign * BASE_DEPTH[1], mid
        hit = LineString([turn((p[0], p[1]), ang), turn((q[0], q[1]), ang)]).intersection(walls)
        if not hit.is_empty:
            out[i] = r[i] + sign * hit.distance(Point(turn((p[0], p[1]), ang)))
    return (out[0], out[1], out[2], out[3])


_KIND_KO = {
    "base_cabinet": "하부장",
    "wall_cabinet": "상부장",
    "tall_cabinet": "키큰장",
    "wardrobe": "붙박이장",
    "island": "아일랜드",
    "shelf": "선반",
}


# ---------------------------------------------------------------- 이동 가구


def _back_to_wall(it: Item, walls: Polygon | MultiPolygon | None) -> float:
    """낱선으로 그린 가구의 회전: 앞면만 벽에 붙어 있으면 180도 돌린다.

    도면의 사각형에는 앞뒤 표시가 없다. 소파·장처럼 벽에 등을 대고 놓인 것으로 본다.
    블록은 그린 사람이 정한 방향이 있어 그대로 둔다.
    """
    if it.block_name or it.guess or walls is None or walls.is_empty:
        return it.rotation
    a = math.radians(it.rotation)
    (x, y), nx, ny = it.center, math.sin(a), -math.cos(a)  # (nx, ny) = 앞쪽
    front, back = (
        walls.distance(Point(x + s * nx * it.depth / 2, y + s * ny * it.depth / 2)) for s in (1, -1)
    )
    return _norm_rot(it.rotation + 180.0) if front <= WALL_BACK_MM < back else it.rotation


def _block_items(space: SpaceData, roles: tuple[str, ...]) -> list[Item]:
    out = []
    for ins in space.inserts:
        if ins.role not in roles or ins.in_block or not ins.outline:
            continue
        ang, w, d = _rect_dims(ins.outline, prefer_angle=ins.rotation)
        out.append(
            Item(ins.outline, _norm_rot(ins.rotation), w, d, ins.role or "", ins.layer, ins.handle, ins.name)
        )
    return out


def _loose_items(
    space: SpaceData, roles: tuple[str, ...], skip: set[str], dims: list[tuple[Pt, float, float]]
) -> list[Item]:
    geoms, recs, hidden = [], [], []
    for s in space.segments:
        if s.role in roles and not s.in_block and s.handle not in skip and s.length > 0:
            geoms.append(LineString([s.a, s.b]))
            recs.append((s.role, s.layer, s.handle))
            hidden.append(is_hidden(s.linetype))
    for a in space.arcs:
        if a.role in roles and not a.in_block and a.handle not in skip:
            pts = [a.point(a.start_angle + a.span * k / 8) for k in range(9)]
            geoms.append(LineString(pts))
            recs.append((a.role, a.layer, a.handle))
            hidden.append(False)
    round_from = len(geoms)  # 이 번호부터는 원
    for c in space.circles:
        if c.role in roles and not c.in_block and c.handle not in skip:
            geoms.append(Point(c.center).buffer(c.radius, quad_segs=4).exterior)
            recs.append((c.role, c.layer, c.handle))
            hidden.append(False)
    if not geoms:
        return []
    tree = STRtree(geoms)
    parent = list(range(len(geoms)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, g in enumerate(geoms):
        for j in tree.query(g.buffer(GROUP_GAP)):
            j = int(j)
            if j != i and g.distance(geoms[j]) <= GROUP_GAP:
                a, b = find(i), find(j)
                if a != b:
                    parent[a] = b
    groups: dict[int, list[int]] = {}
    for i in range(len(geoms)):
        groups.setdefault(find(i), []).append(i)
    out = []
    for idx in [part for g in groups.values() for part in _by_linetype(g, recs, hidden)]:
        role, layer, handle = recs[min(idx, key=lambda i: recs[i][2])]
        lines = [
            (p, q) for i in idx for p, q in zip(geoms[i].coords, list(geoms[i].coords)[1:], strict=False)
        ]
        if min(idx) >= round_from:  # 원만 모인 물건에는 기운 방향이 없다: 도면 축에 맞춘 외곽
            x0, y0, x1, y1 = unary_union([geoms[i] for i in idx]).bounds
            rects = [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]]
            rects = rects if (x1 - x0) * (y1 - y0) >= MIN_FURNITURE_AREA else []
        else:
            rects = _split_group(lines, dims, split=role != "sanitary")
        for rect in rects:
            ang, w, d = _rect_dims(rect)
            out.append(Item(rect, _norm_rot(ang), w, d, role or "", layer, handle))
    return out


def _by_linetype(
    idx: list[int], recs: list[tuple[str | None, str, str]], hidden: list[bool]
) -> list[list[int]]:
    """실선 가구 안의 숨은선: 닫힌 상자(책상 아래 서랍장)는 따로 한 묶음, 낱개 선(상판 아래 선)은 뺀다."""
    solid = [i for i in idx if not hidden[i]]
    if not solid:
        return [idx]
    boxes: dict[str, list[int]] = {}
    for i in idx:
        if hidden[i]:
            boxes.setdefault(recs[i][2], []).append(i)
    return [solid, *(b for b in boxes.values() if len(b) >= 3)]


def _mrr(g) -> list[Pt] | None:
    r = g.minimum_rotated_rectangle
    if r.geom_type != "Polygon" or r.area < MIN_FURNITURE_AREA:
        return None
    return [(float(x), float(y)) for x, y in list(r.exterior.coords)[:-1]]


def _split_group(
    lines: list[tuple[Pt, Pt]], dims: list[tuple[Pt, float, float]], split: bool = True
) -> list[list[Pt]]:
    """붙어 있는 가구 선 묶음 → 가구마다 사각형 하나.

    ① 치수 문자와 크기가 같은 사각형 ② 남은 칸: 이어진 칸들이 네모반듯하면 하나, 아니면 칸마다 하나.
    칸이 없으면(열린 선) 묶음 전체의 외접 사각형.
    """
    whole = _mrr(MultiPoint([p for ln in lines for p in ln]))
    if whole is None:
        return []
    if not split:
        return [whole]
    frame = Frame(lines, dominant_angle(lines))
    area = Polygon(whole)
    found: list[Polygon] = []
    for pos, w, d in dims:
        if area.distance(Point(pos)) > TEXT_REACH:
            continue
        r = rect_with_size(frame, w, d, pos, TEXT_REACH)
        if r is None:
            continue
        g = Polygon(frame.corners(r))
        if any(g.intersection(o).area > 0.5 * min(g.area, o.area) for o in found):
            continue
        found.append(g)
    rest = [
        c for c in cells(lines) if not any(o.buffer(5.0).intersection(c).area > 0.5 * c.area for o in found)
    ]
    if not rest and not found:
        return [whole]
    blobs = unary_union([c.buffer(4.0, join_style="mitre") for c in rest]) if rest else Polygon()
    for blob in [blobs] if isinstance(blobs, Polygon) else blobs.geoms:
        if blob.is_empty:
            continue
        members = [c for c in rest if blob.contains(c.representative_point())]
        box_ = blob.minimum_rotated_rectangle
        if Polygon(blob.exterior).area >= WHOLE_RATIO * box_.area:
            members = [Polygon(blob.exterior).buffer(-4.0, join_style="mitre")]
        else:
            # 네모 칸이 대부분일 때만 나눈다. 둥근 탁자·화분처럼 자잘한 그림은 통째로 하나
            square = sum(m.area for m in members if m.area >= 0.9 * m.minimum_rotated_rectangle.area)
            if square < 0.5 * sum(m.area for m in members):
                members = [box_]
        found.extend(m for m in members if m.area >= MIN_FURNITURE_AREA)
    if not found:
        return [whole]
    return [r for g in found if (r := _mrr(g))]


def _bed_symbols(space: SpaceData, roles: tuple[str, ...], skip: set[str]) -> tuple[list[Item], set[str]]:
    """침대 기호: 사각형의 두 모서리에서 맞은편 변 가운데로 모이는 V자 두 선."""
    segs = [s for s in space.segments if s.role in roles and s.handle not in skip and s.length > 0]
    ang = dominant_angle((s.a, s.b) for s in segs)
    frame = Frame([(s.a, s.b) for s in segs], ang)
    slanted = []
    for s in segs:
        a, b = turn(s.a, -ang), turn(s.b, -ang)
        if min(abs(a[0] - b[0]), abs(a[1] - b[1])) >= 300.0:
            slanted.append((a, b, s))
    items: list[Item] = []
    handles: set[str] = set()
    for i, (a, b, s) in enumerate(slanted):
        for c, d, t in slanted[i + 1 :]:
            tips = [
                (p, q, r) for p, q in ((a, b), (b, a)) for u, r in ((c, d), (d, c)) if math.dist(p, u) <= 20
            ]
            if not tips:
                continue
            tip, q, r = tips[0]
            box_ = (
                min(tip[0], q[0], r[0]),
                min(tip[1], q[1], r[1]),
                max(tip[0], q[0], r[0]),
                max(tip[1], q[1], r[1]),
            )
            w, h = box_[2] - box_[0], box_[3] - box_[1]
            level = abs(q[1] - r[1]) <= 20 and abs(tip[0] - (q[0] + r[0]) / 2) <= 0.05 * w
            upright = abs(q[0] - r[0]) <= 20 and abs(tip[1] - (q[1] + r[1]) / 2) <= 0.05 * h
            if not (level or upright) or min(w, h) < 800 or max(w, h) < 1700:
                continue
            if min(frame.coverage(box_)) < SIDE_COVER:
                continue
            rect = frame.corners(box_)
            rot, iw, idp = _rect_dims(rect)
            items.append(Item(rect, _norm_rot(rot), iw, idp, s.role or "", s.layer, s.handle, guess="침대"))
            zone = Polygon(rect).buffer(60.0)
            handles |= {x.handle for x in segs if zone.contains(LineString([x.a, x.b]))} | {
                s.handle,
                t.handle,
            }
    return items, handles


def _parse_dims(text: str, layer_map: LayerMap) -> tuple[dict[str, float] | None, str]:
    """치수 문자 → ({w, d, h}, 남은 이름 문자). 문자 붙은 치수가 먼저."""
    t = text.replace("\n", " ")
    for pat in layer_map.text_patterns.get("furniture_dims_lettered", []):
        found = {k.lower(): float(v) for k, v in pat.findall(t)}
        if "w" in found and "d" in found:
            rest = pat.sub(" ", t)
            return found, _clean_name(re.sub(r"\*", " ", rest))
    for pat in layer_map.text_patterns.get("furniture_dims", []):
        m = pat.search(t)
        if m:
            vals = [float(x) for x in m.groups() if x]
            dims = {"w": vals[0], "d": vals[1]}
            if len(vals) > 2:
                dims["h"] = vals[2]
            return dims, _clean_name(t[: m.start()] + " " + t[m.end() :])
    return None, _clean_name(t)


def _clean_name(t: str) -> str:
    t = re.sub(r"[*~]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t or re.fullmatch(r"[\d\s.,+\-*/×xX:]+|[hwdHWD]\s*:?\s*\d+", t) or len(t) > 20:
        return ""
    return t


def w_d(it: Item) -> str:
    """경고 문구용 크기."""
    return f"{it.width:.0f}×{it.depth:.0f}mm"


def _size_fits(it: Item, t: TextRec, layer_map: LayerMap) -> bool:
    d = _parse_dims(t.text, layer_map)[0]
    return d is None or _same_size(it, d, SIZE_TOL)


def _same_size(it: Item, d: dict[str, float], tol: float) -> bool:
    return any(
        abs(w - it.width) <= tol * it.width and abs(dp - it.depth) <= tol * it.depth
        for w, dp in ((d["w"], d["d"]), (d["d"], d["w"]))
    )


def _spec_for(it: Item, specs: list[str], layer_map: LayerMap) -> tuple[dict[str, float], str] | None:
    """시트 여백의 제품 사양 문자(`*김치냉장고 w595*h1853*d688`) 중 폭·깊이가 외곽과 같은 것."""
    for text in specs:
        d, name = _parse_dims(text, layer_map)
        if d is not None and "h" in d and _same_size(it, d, SPEC_TOL):
            return d, name
    return None


def _is_panel(it: Item) -> bool:
    """TV 화면처럼 얇고 긴 사각형."""
    return it.depth <= TV_DEPTH and it.width >= TV_MIN_W


def _tv_sets(items: list[Item]) -> tuple[list[Item], dict[int, Item]]:
    """TV 화면이 놓인 장을 찾고(id(화면) → 장), 화면에 붙여 그린 TV 몸체·받침 선은 가구에서 뺀다."""
    stands: dict[int, Item] = {}
    extra: set[int] = set()
    for tv in items:
        if not _is_panel(tv) or not any(TV_NAME.search(t.text) for t in tv.texts):
            continue
        under = [
            s for s in items if s is not tv and not _is_panel(s) and s.poly.buffer(1.0).contains(tv.poly)
        ]
        if under:
            stands[id(tv)] = min(under, key=lambda s: s.poly.area)
        extra |= {
            id(p)
            for p in items
            if p is not tv
            and not p.texts
            and p.width <= tv.width
            and p.depth <= TV_DEPTH
            and p.poly.distance(tv.poly) <= 5.0
        }
    return [it for it in items if id(it) not in extra], stands


def find_furniture(
    space: SpaceData,
    texts: list[TextRec],
    used_texts: set[int],
    skip_handles: set[str],
    layer_map: LayerMap,
    settings_pp: dict[str, Any],
    default_h: float,
    frozen_on_plan: set[str],
    notices: Notices,
    specs: list[str] | None = None,
    walls: Polygon | MultiPolygon | None = None,
    stand_height: Callable[[Polygon, float], float | None] = lambda _rect, _rotation: None,
) -> list[dict[str, Any]]:
    """이동 가구·위생도기·에어컨 → 장면 명세 furniture 항목 (id·room_id는 부르는 쪽에서)."""
    dims_texts = [
        (t.pos, d["w"], d["d"])
        for i, t in enumerate(texts)
        if i not in used_texts and (d := _parse_dims(t.text, layer_map)[0]) is not None
    ]
    beds, bed_handles = _bed_symbols(space, FURNITURE_ROLES, skip_handles)
    items = (
        _block_items(space, FURNITURE_ROLES)
        + beds
        + _loose_items(space, FURNITURE_ROLES, skip_handles | bed_handles, dims_texts)
    )
    # 문자 → 가장 가까운 가구 (600mm 이내)
    if items:
        polys = [it.poly for it in items]
        tree = STRtree(polys)
        for i, t in enumerate(texts):
            if i in used_texts:
                continue
            p = Point(t.pos)
            best = None
            for j in tree.query(p.buffer(TEXT_REACH)):
                d = polys[int(j)].distance(p)
                # 여러 가구 안에 있으면 작은 쪽 (책상 위의 물건), 치수 문자는 크기가 맞는 쪽이 먼저
                wrong_tv = bool(TV_NAME.search(t.text)) and not _is_panel(items[int(j)])
                key = (wrong_tv, not _size_fits(items[int(j)], t, layer_map), round(d), polys[int(j)].area)
                if d <= TEXT_REACH and (best is None or key < best[0]):
                    best = (key, int(j))
            if best is not None:
                items[best[1]].texts.append(t)
    items, stands = _tv_sets(items)
    stand_h = float(settings_pp.get("tv_stand_height_mm", 500))
    out: list[dict[str, Any]] = []
    for it in items:
        texts_sorted = sorted(it.texts, key=lambda t: it.poly.distance(Point(t.pos)))
        dims, name = None, ""
        for t in texts_sorted:
            d, n = _parse_dims(t.text, layer_map)
            if dims is None and d is not None:
                dims = d
                name = name or n
            elif not name and n:
                name = n
        if not name and it.block_name and PRODUCT_BLOCK.match(it.block_name):
            name = it.block_name
        # 제품 사양 문자는 크기가 같아도 다른 가전(`오븐`)에 붙이지 않는다
        if not name or any(k in name for k in COLD_APPLIANCES):
            spec = _spec_for(it, specs or [], layer_map)
            if spec is not None:
                dims = dims or spec[0]
                name = spec[1] if not name or name in spec[1] else name
        if not name and it.guess:
            name = it.guess
            notices.add(
                "PLAN-054",
                "info",
                f"이름 문자가 없는 가구({w_d(it)})를 도면 기호로 보아 '{name}'로 읽었습니다.",
                it.handle,
            )
        w, d, h = it.width, it.depth, default_h
        source = "default"
        if dims is not None:
            dw, dd = dims["w"], dims["d"]
            pair_ok = (abs(dw - w) <= SIZE_TOL * w and abs(dd - d) <= SIZE_TOL * d) or (
                abs(dw - d) <= SIZE_TOL * d and abs(dd - w) <= SIZE_TOL * w
            )
            if pair_ok:
                w, d = (dw, dd) if abs(dw - w) <= SIZE_TOL * w else (dd, dw)
            else:
                notices.add(
                    "PLAN-053",
                    "info",
                    f"가구 치수 문자({dw:.0f}*{dd:.0f})가 도면 외곽 크기({w:.0f}×{d:.0f})와 10% 넘게 달라 외곽 크기를 썼습니다.",
                    it.handle,
                )
            if "h" in dims:
                h = dims["h"]
                source = "plan"
        z, rotation = 0.0, _back_to_wall(it, walls)
        if any(it is s for s in stands.values()) and source == "default":
            if (read := stand_height(Polygon(it.rect), rotation)) is not None:
                h, source = read, "elevation"
            else:
                h = stand_h
            name = name or "TV장"
        if name and TV_NAME.search(name) and _is_panel(it) and source == "default":
            h = w * 9 / 16
            if (stand := stands.get(id(it))) is not None:
                rotation = _back_to_wall(stand, walls)
                z = stand_height(Polygon(stand.rect), rotation) or stand_h
            notices.add(
                "PLAN-055",
                "info",
                f"'{name}'는 화면 비율 16:9로 세웠습니다 (높이 {h:.0f}mm, 바닥에서 {z:.0f}mm).",
                it.handle,
            )
        item: dict[str, Any] = {
            "position": [round(it.center[0], 1) + 0.0, round(it.center[1], 1) + 0.0, z],
            "rotation": rotation,
            "size": [round(w, 1), round(d, 1), round(h, 1)],
            "size_source": source,
            "_rect": it.rect,
        }
        if name:
            item["label"] = name
        else:
            notices.add(
                "PLAN-052",
                "warn",
                f"가구({it.layer} 레이어, {w:.0f}×{d:.0f}mm)에 이름·치수 문자가 없어 외곽 크기의 회색 상자로 둡니다.",
                it.handle,
            )
        out.append(item)
    out.extend(_aircon(space, settings_pp, default_h, frozen_on_plan, layer_map))
    return out


def _aircon(
    space: SpaceData,
    pp: dict[str, Any],
    default_h: float,
    frozen_on_plan: set[str],
    layer_map: LayerMap,
) -> list[dict[str, Any]]:
    """에어컨 블록 (FR-14). 크기 표로 1way·4way, 평면도 시트에서 꺼진 레이어거나 천장형 크기면 천장에."""
    from interior3d.plan_parser.layer_map import norm_layer

    table = pp.get("aircon_kind_by_size", [])
    out = []
    for it in _block_items(space, ("aircon",)):
        label, ceiling = "에어컨", norm_layer(it.layer) in frozen_on_plan
        for row in table:
            tw, td, name, is_ceiling = row[0], row[1], row[2], bool(row[3])
            if (abs(it.width - tw) <= AIRCON_TOL and abs(it.depth - td) <= AIRCON_TOL) or (
                abs(it.width - td) <= AIRCON_TOL and abs(it.depth - tw) <= AIRCON_TOL
            ):
                label, ceiling = name, ceiling or is_ceiling
                break
        out.append(
            {
                "label": label,
                "position": [round(it.center[0], 1) + 0.0, round(it.center[1], 1) + 0.0, 0],
                "rotation": it.rotation,
                "size": [
                    round(it.width, 1),
                    round(it.depth, 1),
                    float(pp.get("ceiling_aircon_height_mm", 300)) if ceiling else default_h,
                ],
                "size_source": "plan",
                "mount": "ceiling" if ceiling else "floor",
                "_rect": it.rect,
            }
        )
    return out


__all__ = ["BuiltinFound", "InsertRec", "find_builtins", "find_furniture", "is_hidden"]
