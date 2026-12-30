"""평면 요소: 열린 선으로 그린 벽 재구성 (FR-7·8), 기둥 (FR-9), 문 (FR-10), 창 (FR-11), 실 영역 (FR-12).

모든 좌표는 모형 공간 mm. 도면에 없는 벽·문·창은 만들지 않고, 판단이 안 되면 경고를 남긴다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field

from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
from shapely.strtree import STRtree

from interior3d.common.warnings import Notices
from interior3d.plan_parser.layer_map import LayerMap
from interior3d.plan_parser.reader import ArcRec, PolyRec, Seg

Pt = tuple[float, float]

JOIN_TOL = 10.0  # 끝점 잇기 (FR-7)
ANGLE_TOL = 1.0  # 평행 판정 (도)
MIN_THICK, MAX_THICK = 50.0, 600.0  # 벽 두께 범위
MIN_OVERLAP = 200.0  # 벽 쌍으로 묶을 최소 겹침 길이
MAX_CORNER = 600.0  # 모서리 채움 최대 길이
MIN_GAP, MAX_GAP = 300.0, 3600.0  # 문·창 틈 길이
DOOR_TOL = 60.0  # 호 반지름과 틈 길이 차 (최소)
DOOR_TOL_RATIO = 0.2  # 문틀이 있으면 틈이 호보다 넓다 (실제 도면 2: 문틀 양쪽 약 40~100mm)
FRAME_DIFF = 50.0  # 이보다 차이 나면 문틀 폭을 씀 (PLAN-013)
WINDOW_JOIN = 100.0  # 창틀 선 사이 틈 병합 (FR-11)
MIN_ROOM_AREA = 1_000_000.0  # 1㎡
PASSAGE_MAX = 1200.0  # 문 없는 통로: 이보다 좁으면 실을 나누고, 넓으면 이어진 한 공간으로 봄
CRACK = 75.0  # 실 나누기에서 메울 가는 틈의 절반
MIN_FILL_AREA = 30_000.0  # 벽 채움으로 볼 최소 면적 (0.03㎡, 콘센트 등 작은 채움 제외)
FILL_THICK = 300.0  # 채움이 있는 도면에서 채움 없이 이보다 두꺼운 선 쌍은 벽이 아니라 바닥
SLIDE_OFFSET = 60.0  # 벽 틈 밖에 붙여 그린 미닫이 문짝까지의 거리
BAND_MAX = 400.0  # 창틀 띠의 최대 두께


# ---------------------------------------------------------------- 선 정리


@dataclass
class Line:
    """같은 직선 위에서 이어 붙인 벽 면 선."""

    theta: float  # 0 ≤ θ < 180
    offset: float  # 법선 방향 거리
    s0: float
    s1: float
    role: str
    handles: set[str] = field(default_factory=set)

    @property
    def u(self) -> Pt:
        a = math.radians(self.theta)
        return (math.cos(a), math.sin(a))

    @property
    def n(self) -> Pt:
        a = math.radians(self.theta)
        return (-math.sin(a), math.cos(a))

    def point(self, s: float, d: float | None = None) -> Pt:
        u, n = self.u, self.n
        d = self.offset if d is None else d
        return (u[0] * s + n[0] * d, u[1] * s + n[1] * d)

    @property
    def length(self) -> float:
        return self.s1 - self.s0

    def geom(self) -> LineString:
        return LineString([self.point(self.s0), self.point(self.s1)])


def _theta(a: Pt, b: Pt) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0


def _proj(p: Pt, theta: float) -> tuple[float, float]:
    a = math.radians(theta)
    return (p[0] * math.cos(a) + p[1] * math.sin(a), -p[0] * math.sin(a) + p[1] * math.cos(a))


def _angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def merge_lines(segs: Iterable[Seg]) -> list[Line]:
    """같은 직선 위 선분을 끝점 10mm 이내면 이어 붙인다."""
    items = []
    for s in segs:
        if s.length < 1.0:
            continue
        th = _theta(s.a, s.b)
        items.append((th, s))
    items.sort(key=lambda x: x[0])
    lines: list[Line] = []
    # 각도 묶음 → 거리 묶음 → 구간 병합
    groups: list[list[tuple[float, Seg]]] = []
    for th, s in items:
        for g in groups:
            if _angle_diff(g[0][0], th) <= 0.3:
                g.append((th, s))
                break
        else:
            groups.append([(th, s)])
    for g in groups:
        th0 = g[0][0]
        rows = []
        for _, s in g:
            sa, da = _proj(s.a, th0)
            sb, db = _proj(s.b, th0)
            rows.append(((da + db) / 2, min(sa, sb), max(sa, sb), s))
        rows.sort(key=lambda r: r[0])
        clusters: list[list[tuple[float, float, float, Seg]]] = []
        for r in rows:
            if clusters and abs(r[0] - clusters[-1][-1][0]) <= 2.0:
                clusters[-1].append(r)
            else:
                clusters.append([r])
        for c in clusters:
            d = sum(r[0] for r in c) / len(c)
            c.sort(key=lambda r: r[1])
            cur: Line | None = None
            role_len: dict[str, float] = {}
            for _, s0, s1, seg in c:
                if cur is not None and s0 <= cur.s1 + JOIN_TOL:
                    cur.s1 = max(cur.s1, s1)
                    cur.handles.add(seg.handle)
                else:
                    if cur is not None:
                        cur.role = max(role_len, key=role_len.get)
                        lines.append(cur)
                    cur = Line(th0, d, s0, s1, seg.role or "wall", {seg.handle})
                    role_len = {}
                role_len[seg.role or "wall"] = role_len.get(seg.role or "wall", 0.0) + (s1 - s0)
            if cur is not None:
                cur.role = max(role_len, key=role_len.get)
                lines.append(cur)
    return lines


# ---------------------------------------------------------------- 벽 쌍


@dataclass
class WallPiece:
    """벽 한 구간 (평행선 쌍의 겹친 부분 + 모서리 채움 + 문·창 틈)."""

    theta: float
    d0: float
    d1: float
    s0: float
    s1: float
    role: str
    poly: Polygon
    lines: tuple[int, int]
    group: int = -1
    filled: bool = False  # 도면의 벽 채움으로 확인된 조각

    @property
    def length(self) -> float:
        return self.s1 - self.s0

    @property
    def thickness(self) -> float:
        return abs(self.d1 - self.d0)

    def rect(self, s0: float, s1: float) -> Polygon:
        a = math.radians(self.theta)
        u, n = (math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))

        def pt(s: float, d: float) -> Pt:
            return (u[0] * s + n[0] * d, u[1] * s + n[1] * d)

        return Polygon([pt(s0, self.d0), pt(s1, self.d0), pt(s1, self.d1), pt(s0, self.d1)])

    def center_point(self, s: float) -> Pt:
        a = math.radians(self.theta)
        u, n = (math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))
        d = (self.d0 + self.d1) / 2
        return (u[0] * s + n[0] * d, u[1] * s + n[1] * d)


def _subtract(intervals: list[tuple[float, float]], cut: tuple[float, float]) -> list[tuple[float, float]]:
    out = []
    for a, b in intervals:
        if cut[1] <= a or cut[0] >= b:
            out.append((a, b))
            continue
        if cut[0] > a:
            out.append((a, cut[0]))
        if cut[1] < b:
            out.append((cut[1], b))
    return out


def _intersect(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out = []
    for x0, x1 in a:
        for y0, y1 in b:
            lo, hi = max(x0, y0), min(x1, y1)
            if hi - lo > 0:
                out.append((lo, hi))
    return out


def pair_lines(lines: list[Line]) -> list[WallPiece]:
    """평행하고 간격 50~600, 겹침 200 이상인 선 쌍을 벽 구간으로. 각 선은 가까운 짝부터 차지한다."""
    geoms = [ln.geom() for ln in lines]
    tree = STRtree(geoms)
    claims: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for i, li in enumerate(lines):
        cands = []
        for j in tree.query(geoms[i].buffer(MAX_THICK + 1)):
            j = int(j)
            if j == i or _angle_diff(li.theta, lines[j].theta) > ANGLE_TOL:
                continue
            lj = lines[j]
            sa, da = _proj(lj.point(lj.s0), li.theta)
            sb, db = _proj(lj.point(lj.s1), li.theta)
            sep = abs((da + db) / 2 - li.offset)
            lo, hi = max(li.s0, min(sa, sb)), min(li.s1, max(sa, sb))
            if MIN_THICK - 1 <= sep <= MAX_THICK and hi - lo >= MIN_OVERLAP:
                cands.append((sep, j, lo, hi))
        free = [(li.s0, li.s1)]
        for _sep, j, lo, hi in sorted(cands):
            got = _intersect(free, [(lo, hi)])
            got = [g for g in got if g[1] - g[0] >= MIN_OVERLAP]
            if got:
                claims[(i, j)] = got
                for g in got:
                    free = _subtract(free, g)
    pieces: list[WallPiece] = []
    for (i, j), ivs in claims.items():
        if i > j or (j, i) not in claims:
            continue
        li, lj = lines[i], lines[j]
        # j의 차지 구간을 i 축으로 옮겨 공통 부분만
        other = []
        for a, b in claims[(j, i)]:
            sa, _ = _proj(lj.point(a), li.theta)
            sb, _ = _proj(lj.point(b), li.theta)
            other.append((min(sa, sb), max(sa, sb)))
        for s0, s1 in _intersect(ivs, other):
            if s1 - s0 < MIN_OVERLAP:
                continue
            _, dj = _proj(lj.point((lj.s0 + lj.s1) / 2), li.theta)
            role = "partition" if "partition" in (li.role, lj.role) else "wall"
            p = WallPiece(li.theta, li.offset, dj, s0, s1, role, Polygon(), (i, j))
            p.poly = p.rect(s0, s1)
            pieces.append(p)
    return pieces


def fill_corners(pieces: list[WallPiece], lines: list[Line]) -> None:
    """한쪽 면 선만 더 뻗은 벽 끝(모서리·T자 이음)을 채운다. 긴 벽이 먼저 차지한다."""
    claimed = unary_union([p.poly for p in pieces]) if pieces else Polygon()
    for p in sorted(pieces, key=lambda p: -p.length):
        if p.filled:
            continue  # 채운 벽의 모서리는 채움이 그대로 맡음
        li, lj = lines[p.lines[0]], lines[p.lines[1]]
        ends_i = (li.s0, li.s1)
        sj = sorted(_proj(lj.point(s), p.theta)[0] for s in (lj.s0, lj.s1))
        for end in (0, 1):
            s_end = p.s0 if end == 0 else p.s1
            sign = -1 if end == 0 else 1
            reach_i = (s_end - ends_i[0]) if end == 0 else (ends_i[1] - s_end)
            reach_j = (s_end - sj[0]) if end == 0 else (sj[1] - s_end)
            reach = max(reach_i, reach_j)
            if reach <= 1.0 or min(reach_i, reach_j) > 1.0:
                continue  # 둘 다 끝났거나 둘 다 계속됨 (그 쪽은 다른 짝이 맡음)
            if reach > MAX_CORNER:
                # 한쪽 면만 계속됨: 가까이에 이어지는 벽이 있을 때 거기까지만 (T자 이음). 없으면 벽이 끝난 것
                probe = p.rect(min(s_end, s_end + sign * MAX_CORNER), max(s_end, s_end + sign * MAX_CORNER))
                ahead = [
                    min(abs(_proj(c, p.theta)[0] - s_end) for c in _coords(hit))
                    for q in pieces
                    if q is not p and (hit := probe.buffer(-1.0).intersection(q.poly)).area > 1.0
                ]
                if not ahead:
                    continue
                ext = min(ahead) + 1.0
            else:
                ext = reach
            zone = p.rect(min(s_end, s_end + sign * ext), max(s_end, s_end + sign * ext))
            free = zone.difference(claimed)
            if free.area < 1.0:
                continue
            parts = list(free.geoms) if isinstance(free, MultiPolygon) else [free]
            touch = [g for g in parts if g.distance(p.poly) < 0.5]
            if not touch:
                continue
            # 붙은 부분까지만 (이어진 범위)
            s_vals = [_proj(c, p.theta)[0] for g in touch for c in g.exterior.coords]
            if end == 0:
                p.s0 = min(p.s0, min(s_vals))
            else:
                p.s1 = max(p.s1, max(s_vals))
            p.poly = p.rect(p.s0, p.s1)
            claimed = claimed.union(p.poly)


def solid_fills(polys: list[PolyRec]) -> Polygon | MultiPolygon:
    """벽 채움(`wall_hatch`의 단색 채움) = 도면이 직접 알려 주는 벽 단면 (FR-7)."""
    shapes = [Polygon(p.points).buffer(0) for p in polys if p.role == "wall_hatch" and p.hatch and p.solid]
    if not shapes:
        return Polygon()
    u = unary_union(shapes).buffer(1.0, join_style="mitre").buffer(-1.0, join_style="mitre")
    keep = [g for g in _polygons(u) if g.area >= MIN_FILL_AREA]
    return unary_union(keep) if keep else Polygon()


def fit_to_fills(pieces: list[WallPiece], fills: Polygon | MultiPolygon) -> list[WallPiece]:
    """벽 조각을 채움에 맞춘다: 채운 벽은 채움 범위까지만, 채움 사이의 빈 바닥을 벽으로 본 쌍은 버린다."""
    if fills.is_empty:
        return pieces
    edge = fills.boundary.buffer(5.0)
    solid = fills.buffer(1.0)
    out = []
    for p in pieces:
        hit = p.poly.intersection(fills)
        if hit.area < 0.2 * p.poly.area:
            faces = [
                LineString([_pt(p, p.s0, d), _pt(p, p.s1, d)]).intersection(edge).length for d in (p.d0, p.d1)
            ]
            if p.thickness > FILL_THICK or min(faces) > 0.7 * p.length:
                continue
            out.append(p)
            continue
        for g in _polygons(hit):
            ss = [_proj(c, p.theta)[0] for c in g.exterior.coords]
            if max(ss) - min(ss) < MIN_OVERLAP / 2:
                continue
            q = WallPiece(p.theta, p.d0, p.d1, min(ss), max(ss), p.role, Polygon(), p.lines, filled=True)
            # 선이 짧게 끊겨 있어도 채움이 이어지는 데까지가 벽이다 (문 옆 짧은 벽 끝)
            q.s0 -= _filled_reach(q, q.s0, -1, solid)
            q.s1 += _filled_reach(q, q.s1, 1, solid)
            q.poly = q.rect(q.s0, q.s1)
            if not any(
                o.filled and o.poly.symmetric_difference(q.poly).area < 0.05 * q.poly.area for o in out
            ):
                out.append(q)
    return out


def _filled_reach(p: WallPiece, s_end: float, sign: int, solid: Polygon | MultiPolygon) -> float:
    """벽 끝에서 같은 두께로 채움이 이어지는 거리."""
    far = s_end + sign * MAX_GAP
    probe = p.rect(min(s_end, far), max(s_end, far))
    holes = [g for g in _polygons(probe.difference(solid)) if g.area > 100.0]
    if not holes:
        return MAX_GAP
    return max(0.0, min(abs(_proj(c, p.theta)[0] - s_end) for g in holes for c in g.exterior.coords) - 1.0)


def drop_thresholds(pieces: list[WallPiece], arcs: list[ArcRec]) -> list[WallPiece]:
    """문 자리를 가로지르는 문지방 선 쌍을 벽에서 뺀다: 채움이 없고, 길이가 문 폭과 같고, 닫힌 문짝 위에 놓인 것."""
    doors = [a for a in arcs if a.radius >= MIN_GAP and 60.0 <= _angle_span(a) <= 180.0]

    def is_threshold(p: WallPiece) -> bool:
        near = p.poly.buffer(DOOR_TOL)
        return any(
            abs(p.length - a.radius) <= 1.5 * DOOR_TOL
            and near.contains(Point(a.center))
            and near.contains(Point(_closed_end(a, p)))
            for a in doors
        )

    return [p for p in pieces if p.filled or not is_threshold(p)]


def _polygons(g) -> list[Polygon]:
    if g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    return [p for sub in getattr(g, "geoms", []) for p in _polygons(sub)]


def _without_holes(g: Polygon) -> list[Polygon]:
    """구멍 있는 다각형을 구멍 없는 조각으로 나눈다 (장면 명세의 외곽은 구멍을 못 가짐)."""
    if not g.interiors:
        return [g]
    c = Polygon(g.interiors[0]).centroid
    x0, y0, x1, y1 = g.bounds
    left, right = box(x0 - 1, y0 - 1, c.x, y1 + 1), box(c.x, y0 - 1, x1 + 1, y1 + 1)
    return [q for half in (left, right) for h in _polygons(g.intersection(half)) for q in _without_holes(h)]


# ---------------------------------------------------------------- 문·창


@dataclass
class OpeningFound:
    type: str  # door | window
    center: Pt
    width: float
    rotation: float
    swing: str | None
    pieces: list[int]
    handles: list[str] = field(default_factory=list)
    wall_id: str = ""
    zone: Polygon | None = None


@dataclass
class Gap:
    piece: int
    s0: float
    s1: float
    zone: Polygon
    other: int | None  # 같은 줄의 반대편 벽 조각 (없으면 다른 벽에 닿음)


def find_gaps(pieces: list[WallPiece], obstacles: list[Polygon]) -> list[Gap]:
    """벽 끝에서 같은 두께 띠를 따라가다 다른 벽(또는 기둥)에 닿는 틈."""
    allp = [p.poly for p in pieces] + obstacles
    tree = STRtree(allp)
    gaps: list[Gap] = []
    seen: list[Polygon] = []
    for k, p in enumerate(pieces):
        for end in (0, 1):
            s_end = p.s1 if end == 1 else p.s0
            sign = 1 if end == 1 else -1
            cap = LineString([_pt(p, s_end, p.d0), _pt(p, s_end, p.d1)])
            if any(int(j) != k and allp[int(j)].distance(cap) < 1.0 for j in tree.query(cap.buffer(1.0))):
                continue  # 이미 다른 벽에 붙은 끝 (모서리·T자)
            probe = p.rect(min(s_end, s_end + sign * MAX_GAP), max(s_end, s_end + sign * MAX_GAP))
            probe_core = probe.buffer(-1.0)
            best, best_dist, other = None, None, None
            for idx in tree.query(probe_core):
                idx = int(idx)
                if idx == k:
                    continue
                inter = probe_core.intersection(allp[idx])
                if inter.is_empty:
                    continue
                dists = [abs(_proj(c, p.theta)[0] - s_end) for c in _coords(inter)]
                dist = min(dists)
                if best_dist is None or dist < best_dist:
                    best, best_dist = idx, dist
            if best is None or best_dist is None or not (MIN_GAP - 1 <= best_dist <= MAX_GAP):
                continue
            if best < len(pieces):
                q = pieces[best]
                same_line = (
                    _angle_diff(q.theta, p.theta) <= ANGLE_TOL
                    and abs(min(q.d0, q.d1) - min(p.d0, p.d1)) <= JOIN_TOL
                    and abs(max(q.d0, q.d1) - max(p.d0, p.d1)) <= JOIN_TOL
                )
                other = best if same_line else None
            a, b = sorted((s_end, s_end + sign * best_dist))
            zone = p.rect(a, b)
            if any(zone.symmetric_difference(z).area < 10 for z in seen):
                continue
            seen.append(zone)
            gaps.append(Gap(k, a, b, zone, other))
    return gaps


def _pt(p: WallPiece, s: float, d: float) -> Pt:
    a = math.radians(p.theta)
    return (math.cos(a) * s - math.sin(a) * d, math.sin(a) * s + math.cos(a) * d)


def _coords(g) -> list[Pt]:
    if hasattr(g, "geoms"):
        return [c for sub in g.geoms for c in _coords(sub)]
    if isinstance(g, Polygon):
        return list(g.exterior.coords)
    return list(g.coords)


def _swing(hinge: Pt, open_pt: Pt, center_face: Pt) -> str:
    """열리는 쪽을 보고 섰을 때 경첩이 왼쪽이면 left (docs/scene-spec: 문 열림 방향)."""
    side = (open_pt[0] - hinge[0], open_pt[1] - hinge[1])
    left = (-side[1], side[0])
    rel = (hinge[0] - center_face[0], hinge[1] - center_face[1])
    return "left" if rel[0] * left[0] + rel[1] * left[1] > 0 else "right"


def match_openings(
    pieces: list[WallPiece],
    gaps: list[Gap],
    arcs: list[ArcRec],
    window_segs: list[Seg],
    notices: Notices,
    door_segs: list[Seg] | None = None,
) -> list[OpeningFound]:
    """틈마다 문 호·창틀 선을 찾아 개구부로. 호 없이 평행한 문짝 선만 있으면 미닫이 (PLAN-012).
    어느 틈에도 없는 문 호는 PLAN-010."""
    found: list[OpeningFound] = []
    used_arcs: set[int] = set()
    taken: list[Polygon] = []  # 이미 문·창을 놓은 틈 (겹쳐 그린 벽 때문에 같은 틈이 두 번 나오는 경우)
    # 문 호가 있는 틈부터: 같은 자리를 창·미닫이가 먼저 차지하지 않게
    swing_arcs = [Point(a.center) for a in arcs if 60.0 <= _angle_span(a) <= 180.0 and a.radius >= MIN_GAP]
    gaps = sorted(
        gaps, key=lambda g: not any(g.zone.distance(c) <= pieces[g.piece].thickness for c in swing_arcs)
    )
    for gap in gaps:
        if any(gap.zone.intersection(z).area > 0.4 * min(gap.zone.area, z.area) for z in taken):
            continue
        n_before = len(found)
        _match_gap(pieces, gap, arcs, used_arcs, window_segs, notices, door_segs or [], found)
        if len(found) > n_before:
            taken.append(gap.zone)
            for o in found[n_before:]:
                o.zone = gap.zone
    _absorb_two_way(arcs, used_arcs)
    for i, a in enumerate(arcs):
        if i not in used_arcs and a.radius >= MIN_GAP and 60.0 <= _angle_span(a) <= 180.0:
            notices.add(
                "PLAN-010",
                "error",
                f"문 열림 호(반지름 {a.radius:.0f}mm)가 어느 벽 틈에도 걸치지 않습니다. 도면에서 문 위치를 확인하세요.",
                a.handle,
            )
    return found


def _absorb_two_way(arcs: list[ArcRec], used: set[int]) -> None:
    """양쪽으로 열리는 문: 이미 쓴 호와 경첩이 같고 반지름이 비슷한 호는 같은 문이다 (실제 도면 1)."""
    for i, a in enumerate(arcs):
        if i in used:
            continue
        for j in tuple(used):
            b = arcs[j]
            if math.dist(a.center, b.center) <= 150.0 and abs(a.radius - b.radius) <= 0.1 * b.radius:
                used.add(i)
                break


def _match_gap(
    pieces: list[WallPiece],
    gap: Gap,
    arcs: list[ArcRec],
    used_arcs: set[int],
    window_segs: list[Seg],
    notices: Notices,
    door_segs: list[Seg],
    found: list[OpeningFound],
) -> None:
    """틈 하나에서 문 또는 창을 찾아 found에 더한다."""
    p = pieces[gap.piece]
    g_len = gap.s1 - gap.s0
    zone_near = gap.zone.buffer(p.thickness + DOOR_TOL)
    near = [
        (i, a)
        for i, a in enumerate(arcs)
        if i not in used_arcs and zone_near.contains(Point(a.center)) and 60.0 <= _angle_span(a) <= 180.0
    ]
    center = p.center_point((gap.s0 + gap.s1) / 2)
    rotation = round(p.theta % 180.0, 3)
    pieces_idx = [gap.piece] + ([gap.other] if gap.other is not None else [])
    tol = max(DOOR_TOL, DOOR_TOL_RATIO * g_len)
    single = [(i, a) for i, a in near if abs(a.radius - g_len) <= tol]
    double = None
    for x in range(len(near)):
        for y in range(x + 1, len(near)):
            (i, a), (j, b) = near[x], near[y]
            if abs(a.radius + b.radius - g_len) <= tol and math.dist(a.center, b.center) >= g_len - tol * 2:
                double = ((i, a), (j, b))
    if double and not single:
        (i, a), (j, b) = double
        used_arcs.update((i, j))
        width = _frame_width(a.radius + b.radius, g_len, a.handle, notices)
        found.append(
            OpeningFound("door", center, width, rotation, "double", pieces_idx, [a.handle, b.handle])
        )
        return
    if single:
        i, a = min(single, key=lambda x: abs(x[1].radius - g_len))
        used_arcs.add(i)
        swing = _arc_swing(a, p, center)
        width = _frame_width(round(a.radius, 3), g_len, a.handle, notices)
        found.append(OpeningFound("door", center, width, rotation, swing, pieces_idx, [a.handle]))
        return
    # 긴 틈 안의 문 여러 개 (문 사이 짧은 벽 끝이 틈을 막지 않는 경우): 호마다 경첩에서 벽 방향으로 폭/2
    many = [(i, a) for i, a in near if MIN_GAP - 1 <= a.radius <= g_len - tol]
    if many:
        for i, a in many:
            used_arcs.add(i)
            closed = _closed_end(a, p)
            hinge_s = _proj(a.center, p.theta)[0]
            s_mid = hinge_s + (_proj(closed, p.theta)[0] - hinge_s) / 2
            s_mid = min(max(s_mid, gap.s0 + a.radius / 2), gap.s1 - a.radius / 2)
            c = p.center_point(s_mid)
            found.append(
                OpeningFound(
                    "door", c, round(a.radius, 3), rotation, _arc_swing(a, p, c), pieces_idx, [a.handle]
                )
            )
        return
    # 미닫이: 틈 안에 벽과 평행한 문짝 선 (FR-10)
    inner = gap.zone.buffer(2.0)
    # 문짝을 벽면에 붙여 벽 바깥쪽에 그리기도 한다 (실제 도면 2 세탁실)
    leaf = _parallel_cover(door_segs, gap.zone.buffer(SLIDE_OFFSET), p.theta)
    if leaf and _cover_len(leaf) >= 0.6 * g_len:
        handles = [h for _, h in leaf]
        found.append(OpeningFound("door", center, round(g_len, 3), rotation, "sliding", pieces_idx, handles))
        notices.add(
            "PLAN-012",
            "info",
            f"열림 호가 없는 문(폭 {g_len:.0f}mm)을 미닫이로 처리했습니다.",
            handles[0],
        )
        return
    # 창: 틈 안의 평행한 창틀 선
    ivs = []
    handles = []
    for s in window_segs:
        if _angle_diff(_theta(s.a, s.b), p.theta) > ANGLE_TOL:
            continue
        ls = LineString([s.a, s.b])
        if not ls.intersects(inner) or ls.intersection(inner).length < MIN_OVERLAP / 2:
            continue
        sa, sb = _proj(s.a, p.theta)[0], _proj(s.b, p.theta)[0]
        ivs.append((min(sa, sb), max(sa, sb)))
        handles.append(s.handle)
    if ivs:
        ivs.sort()
        runs = [list(ivs[0])]
        for a0, a1 in ivs[1:]:
            if a0 <= runs[-1][1] + WINDOW_JOIN:
                runs[-1][1] = max(runs[-1][1], a1)
            else:
                runs.append([a0, a1])
        for r0, r1 in runs:
            r0, r1 = max(r0, gap.s0), min(r1, gap.s1)
            if r1 - r0 >= MIN_GAP / 2:
                found.append(
                    OpeningFound(
                        "window",
                        p.center_point((r0 + r1) / 2),
                        round(r1 - r0, 3),
                        rotation,
                        None,
                        pieces_idx,
                        handles,
                    )
                )


def _closed_end(a: ArcRec, p: WallPiece) -> Pt:
    """호의 두 끝 중 벽 축에 가까운 끝 = 닫힌 문짝 끝."""
    pts = [a.point(a.start_angle), a.point(a.end_angle)]
    return min(pts, key=lambda q: abs(_proj(q, p.theta)[1] - (p.d0 + p.d1) / 2))


def _arc_swing(a: ArcRec, p: WallPiece, center: Pt) -> str:
    pts = [a.point(a.start_angle), a.point(a.end_angle)]
    open_pt = max(pts, key=lambda q: abs(_proj(q, p.theta)[1] - (p.d0 + p.d1) / 2))
    return _swing(a.center, open_pt, center)


def _frame_width(arc_width: float, gap_len: float, handle: str, notices: Notices) -> float:
    """호 반지름과 문틀 폭(벽 틈)이 50mm 넘게 다르면 문틀 폭 + PLAN-013 (FR-10)."""
    if abs(arc_width - gap_len) > FRAME_DIFF:
        notices.add(
            "PLAN-013",
            "info",
            f"문틀 폭({gap_len:.0f}mm)과 열림 호 반지름({arc_width:.0f}mm)이 50mm 넘게 달라 문틀 폭을 썼습니다.",
            handle,
        )
        return round(gap_len, 3)
    return round(arc_width, 3)


def _parallel_cover(segs: list[Seg], zone: Polygon, theta: float) -> list[tuple[tuple[float, float], str]]:
    """zone 안의 theta 방향 선분들의 (투영 구간, 핸들)."""
    out = []
    for s in segs:
        if s.length < 50 or _angle_diff(_theta(s.a, s.b), theta) > ANGLE_TOL:
            continue
        ls = LineString([s.a, s.b])
        if not ls.intersects(zone):
            continue
        part = ls.intersection(zone)
        if part.length < 50:
            continue
        xs = [_proj(c, theta)[0] for c in _coords(part)]
        out.append(((min(xs), max(xs)), s.handle))
    return out


def _cover_len(items: list[tuple[tuple[float, float], str]]) -> float:
    ivs = sorted(iv for iv, _ in items)
    total, cur = 0.0, None
    for a, b in ivs:
        if cur is None or a > cur[1]:
            if cur is not None:
                total += cur[1] - cur[0]
            cur = [a, b]
        else:
            cur[1] = max(cur[1], b)
    if cur is not None:
        total += cur[1] - cur[0]
    return total


def _angle_span(a: ArcRec) -> float:
    return a.span


# ---------------------------------------------------------------- 기둥


def find_columns(polys: list[PolyRec], fills: list[PolyRec]) -> tuple[list[Polygon], set[str]]:
    """벽 레이어의 닫힌 사각형 중 채움(해치)과 겹치는 것 = 기둥 (FR-9). 그 핸들 목록도 돌려줌."""
    cols, handles = [], set()
    fill_geoms = [Polygon(f.points).buffer(0) for f in fills]
    for p in polys:
        if p.role not in ("wall", "partition") or len(p.points) < 4:
            continue
        g = Polygon(p.points).buffer(0)
        if g.is_empty or g.area < 50_000:  # 0.05㎡ 미만은 기둥 아님
            continue
        minx, miny, maxx, maxy = g.bounds
        if max(maxx - minx, maxy - miny) > 1500:
            continue
        if any(not f.is_empty and f.intersection(g).area > 0.5 * g.area for f in fill_geoms):
            cols.append(g)
            handles.add(p.handle)
    return cols, handles


# ---------------------------------------------------------------- 창틀 띠


def window_bands(
    window_segs: list[Seg], taken: Polygon | MultiPolygon
) -> list[tuple[Polygon, float, Pt, float, list[str]]]:
    """벽 선 없이 창틀 선만으로 그린 외벽 (발코니 창, 커튼월) → (띠 외곽, 각도, 가운데, 길이, 핸들).

    taken(이미 찾은 벽·문·창 자리)과 겹치는 부분은 뺀다.
    """
    lines = [ln for ln in merge_lines(window_segs) if ln.length >= MIN_GAP]
    parent = list(range(len(lines)))

    def find(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for i, a in enumerate(lines):
        for j in range(i):
            b = lines[j]
            if _angle_diff(a.theta, b.theta) > 0.3 or abs(a.theta - b.theta) > 90:
                continue
            overlap = min(a.s1, b.s1) - max(a.s0, b.s0)
            same_line = abs(a.offset - b.offset) <= 2 * JOIN_TOL
            if (same_line and overlap >= -WINDOW_JOIN) or (
                abs(a.offset - b.offset) <= BAND_MAX / 2 and overlap >= 0.5 * min(a.length, b.length)
            ):
                parent[find(i)] = find(j)
    groups: dict[int, list[Line]] = {}
    for i, ln in enumerate(lines):
        groups.setdefault(find(i), []).append(ln)
    out = []
    blocked = taken.buffer(1.0)
    for g in groups.values():
        d0, d1 = min(x.offset for x in g), max(x.offset for x in g)
        if not MIN_THICK / 2 <= d1 - d0 <= BAND_MAX:
            continue
        ref = g[0]
        handles = sorted({h for x in g for h in x.handles})
        s0, s1 = min(x.s0 for x in g), max(x.s1 for x in g)
        band = Polygon([ref.point(s0, d0), ref.point(s1, d0), ref.point(s1, d1), ref.point(s0, d1)])
        for part in _polygons(band.difference(blocked)):
            ss = [_proj(c, ref.theta)[0] for c in part.exterior.coords]
            a0, a1 = min(ss), max(ss)
            if a1 - a0 < MIN_GAP or part.area < 0.6 * (a1 - a0) * (d1 - d0):
                continue
            rect = Polygon([ref.point(a0, d0), ref.point(a1, d0), ref.point(a1, d1), ref.point(a0, d1)])
            out.append((rect, ref.theta, ref.point((a0 + a1) / 2, (d0 + d1) / 2), a1 - a0, handles))
    return out


def curved_corners(arcs: list[ArcRec]) -> list[Polygon]:
    """중심이 같은 두 호(곡선 외벽의 안팎 면) → 부채꼴 띠."""
    out = []
    used: set[int] = set()
    for i, a in enumerate(arcs):
        if i in used:
            continue
        near = [
            (abs(a.radius - b.radius), j)
            for j, b in enumerate(arcs)
            if j != i
            and j not in used
            and math.dist(a.center, b.center) <= MIN_THICK
            and MIN_THICK <= abs(a.radius - b.radius) <= BAND_MAX
            and abs(a.span - b.span) <= 5.0
        ]
        if not near:
            continue
        j = max(near)[1]
        b = arcs[j]
        used |= {i, j}
        n = 12
        pa = [a.point(a.start_angle + a.span * k / n) for k in range(n + 1)]
        pb = [b.point(b.start_angle + b.span * k / n) for k in range(n + 1)]
        ring = Polygon(pa + pb[::-1]).buffer(0)
        if isinstance(ring, Polygon) and ring.area > 0:
            out.append(ring)
    return out


# ---------------------------------------------------------------- 전체


def split_rooms(barrier: Polygon | MultiPolygon) -> list[Polygon]:
    """벽·문·창으로 막힌 선 사이의 닫힌 빈 곳 (1㎡ 이상)."""
    if barrier.is_empty:
        return []
    closed = barrier.buffer(CRACK, join_style="mitre").buffer(-CRACK, join_style="mitre")
    x0, y0, x1, y1 = closed.bounds
    free = box(x0 - 1000, y0 - 1000, x1 + 1000, y1 + 1000).difference(closed)
    rooms = []
    for g in _polygons(free):
        if g.bounds[0] < x0 - 500 or g.area < MIN_ROOM_AREA:  # 바깥
            continue
        r = _clean(Polygon(g.exterior))
        if not isinstance(r, Polygon):
            r = max(r.geoms, key=lambda x: x.area)
        rooms.append(r)
    return rooms


@dataclass
class PlanGeometry:
    walls: list[tuple[Polygon, str]]  # (외곽, kind)
    openings: list[OpeningFound]
    rooms: list[Polygon]
    hidden: list[Seg]
    wall_union: Polygon | MultiPolygon


def reconstruct(
    segments: list[Seg],
    polys: list[PolyRec],
    arcs: list[ArcRec],
    window_segs: list[Seg],
    layer_map: LayerMap,
    notices: Notices,
    door_segs: list[Seg] | None = None,
    outer_arcs: list[ArcRec] | None = None,
) -> PlanGeometry:
    """벽 → 기둥 → 문·창 → 실 순서로 평면을 재구성한다."""
    hidden = [s for s in segments if layer_map.ignores_linetype(s.role or "", s.layer, s.linetype)]
    fills = [p for p in polys if p.role == "wall_hatch"]
    columns, col_handles = find_columns(polys, fills)
    solid = [s for s in segments if s not in hidden and s.handle not in col_handles]
    lines = merge_lines(solid)
    solids = solid_fills(polys)
    pieces = drop_thresholds(fit_to_fills(pair_lines(lines), solids), arcs)
    fill_corners(pieces, lines)
    body = unary_union([p.poly for p in pieces]) if pieces else Polygon()
    rest = solids.difference(body).buffer(-2.0, join_style="mitre").buffer(2.0, join_style="mitre")
    rest_parts = [q for g in _polygons(rest) if g.area >= 1000 for q in _without_holes(g)]
    columns = [c for c in columns if c.difference(solids).area > 0.1 * c.area]
    gaps = find_gaps(pieces, columns + rest_parts)
    openings = match_openings(pieces, gaps, arcs, window_segs, notices, door_segs)

    # 개구부가 있는 틈으로 벽 조각을 잇는다
    parent = list(range(len(pieces)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    bridge: dict[int, list[Polygon]] = {}
    closures: list[Polygon] = []  # 문·창 없는 틈 (통로): 실을 나누는 데만 씀
    for gap in gaps:
        if not any(gap.piece in o.pieces and _same_gap(o, gap, pieces) for o in openings):
            if gap.s1 - gap.s0 <= PASSAGE_MAX:
                closures.append(gap.zone)
            continue
        bridge.setdefault(gap.piece, []).append(gap.zone)
        if gap.other is not None:
            a, b = find(gap.piece), find(gap.other)
            if a != b:
                parent[a] = b
    groups: dict[int, list[int]] = {}
    for i in range(len(pieces)):
        groups.setdefault(find(i), []).append(i)
    walls: list[tuple[Polygon, str]] = []
    placed: Polygon | MultiPolygon = Polygon()
    # 문·창이 있는 벽부터 놓고, 뒤의 벽은 겹치는 모서리를 뺀다
    for idx in sorted(groups.values(), key=lambda v: not any(i in bridge for i in v)):
        shapes = [pieces[i].poly for i in idx] + [z for i in idx for z in bridge.get(i, [])]
        u = unary_union(shapes).buffer(0.01).buffer(-0.01)
        if solids.area > 0 and not placed.is_empty:
            u = u.difference(placed)
        placed = unary_union([placed, u])
        role = (
            "partition"
            if sum(pieces[i].length for i in idx if pieces[i].role == "partition")
            > sum(pieces[i].length for i in idx if pieces[i].role != "partition")
            else "wall"
        )
        for g in [q for h in _polygons(u) for q in _without_holes(h)]:
            if g.area < 1.0:
                continue
            for i in idx:
                pieces[i].group = len(walls)
            walls.extend((q, role) for q in _polygons(_clean(g)))
    for c in columns + rest_parts:
        walls.extend((q, "wall") for q in _polygons(_clean(c)))
    for o in openings:
        zone = o.zone
        hits = [w.intersection(zone).area for w, _ in walls] if zone is not None else []
        o.pieces = [hits.index(max(hits))] if hits else [pieces[i].group for i in o.pieces]
    taken = unary_union([w for w, _ in walls]) if walls else Polygon()
    for rect, theta, center, length, handles in window_bands(window_segs, taken):
        openings.append(
            OpeningFound(
                "window",
                center,
                round(length, 3),
                round(theta % 180.0, 3),
                None,
                [len(walls)],
                handles,
                zone=rect,
            )
        )
        walls.append((_clean(rect), "wall"))
    for ring in curved_corners(outer_arcs or []):
        for g in _polygons(ring.difference(taken)):
            if g.area >= MIN_FILL_AREA / 2:
                walls.extend((q, "wall") for q in _polygons(_clean(g)))

    wall_union = unary_union([w for w, _ in walls]) if walls else Polygon()
    closed = unary_union([wall_union, *closures]) if closures else wall_union
    # 창틀 선과 벽 사이의 가는 틈은 메우고, 벽·창으로 둘러싸인 빈 곳을 실로 본다
    frames = [LineString([s.a, s.b]).buffer(5.0, cap_style="flat") for s in window_segs if s.length > 0]
    rooms = split_rooms(unary_union([closed, *frames]))

    # 짝을 못 찾은 벽 선 (PLAN-001)
    cover = wall_union.buffer(5.0) if not wall_union.is_empty else Polygon()
    if not solids.is_empty:
        cover = cover.union(solids.buffer(5.0))
    for s in solid:
        if s.from_arc or s.length < 50:
            continue
        rest = LineString([s.a, s.b]).difference(cover)
        if rest.length > 50:
            notices.add(
                "PLAN-001",
                "warn",
                f"벽 선({s.layer}, 길이 {rest.length:.0f}mm)의 반대쪽 면을 찾지 못해 3D에서 뺐습니다.",
                s.handle,
            )
    if hidden:
        notices.add(
            "PLAN-003",
            "info",
            f"가벽 레이어의 숨은선 {len(hidden)}개는 철거·계획선으로 보고 3D에 세우지 않았습니다.",
            hidden[0].handle,
        )
    return PlanGeometry(walls, openings, rooms, hidden, wall_union)


def _same_gap(o: OpeningFound, gap: Gap, pieces: list[WallPiece]) -> bool:
    return gap.zone.buffer(pieces[gap.piece].thickness).contains(Point(o.center))


def _clean(g: Polygon) -> Polygon:
    """반시계, 같은 직선 위 점 제거, 0.1mm 반올림 (FR-19)."""
    g = orient(g.simplify(0.5, preserve_topology=True), sign=1.0)
    pts = [(round(x, 1), round(y, 1)) for x, y in list(g.exterior.coords)[:-1]]
    out = Polygon(pts)
    if not out.is_valid:
        out = out.buffer(0)
    return orient(out, sign=1.0)


def polygon_points(g: Polygon) -> list[list[float]]:
    """장면 명세용 점 목록 (마지막 점 반복 없음)."""
    return [[round(x, 1) + 0.0, round(y, 1) + 0.0] for x, y in list(g.exterior.coords)[:-1]]


def bbox_filter(
    items: Iterable, getter, b: tuple[float, float, float, float], margin: float = 1000.0
) -> list:
    """후보 상자 안(여유 포함)의 기록만."""
    area = box(b[0] - margin, b[1] - margin, b[2] + margin, b[3] + margin)
    return [it for it in items if all(area.contains(Point(p)) for p in getter(it))]
