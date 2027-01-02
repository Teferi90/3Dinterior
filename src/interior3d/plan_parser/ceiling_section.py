"""입면도에 그린 천장 단면 읽기 (FR-15g): 간접조명 단의 선반·턱과 그 안의 조명, 입면의 장 높이.

회사 도면(실제 도면 2 거실 B·D 입면)에서 확인한 단면 모양:
- 선반 = 우물천장 옆면에서 안쪽으로 나온 아랫선 + 끝에서 짧게 올라가는 턱(바깥·안쪽 세로선과 윗선)
- 턱 안쪽에 조명 홈 바닥선이 있고, 홈 바깥쪽은 우물 옆면이거나 선반 위에서 올라가는 막음 벽
- 조명은 홈 안에 그린 십자선 블록
선이 이 모양을 모두 갖췄을 때만 읽는다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

from interior3d.plan_parser.elevations import POS_TOL, Elevation, _joined, _proj
from interior3d.plan_parser.reader import Seg

Pt = tuple[float, float]
TOL = 2.0  # 단면 선끼리 맞닿은 것으로 볼 거리
LIP_H = (20.0, 200.0)  # 턱 높이 범위
LIP_W = 60.0  # 턱 두께 최대
MAX_REACH = 1200.0  # 선반이 안쪽으로 나오는 최대 길이
MIN_TROUGH = 30.0  # 조명 홈 최소 폭
LAMP_MARK = 100.0  # 조명 십자선 최대 길이


@dataclass(frozen=True)
class Shelf:
    """간접조명 단 하나. 가로 값은 우물 옆면에서 안쪽으로 잰 거리, 높이는 바닥에서 잰 값."""

    bottom: float  # 선반 아랫면
    floor: float  # 조명 홈 바닥 (선반 윗면)
    lip_top: float
    reach: float  # 선반 끝 (턱 바깥면)
    lip_in: float  # 턱 안쪽 면
    back: float  # 조명 홈 바깥쪽 벽 (0 = 우물 옆면)
    lamp: float | None  # 조명 십자선의 높이


@dataclass
class Cove:
    """우물 한 변의 간접조명 단들. `inward`는 그 변에서 우물 안쪽을 향하는 단위 벡터."""

    inward: Pt
    shelves: list[Shelf]


class _Lines:
    """한쪽 옆면을 원점으로, 우물 안쪽을 +로 놓은 단면 선."""

    def __init__(self, segs: list[Seg], x: float, sign: float, floor: float) -> None:
        self.h: list[tuple[float, float, float]] = []  # (높이, 시작, 끝)
        self.v: list[tuple[float, float, float]] = []  # (위치, 아래, 위)
        self.marks_h: list[tuple[float, float, float]] = []
        self.marks_v: list[tuple[float, float, float]] = []
        for s in segs:
            ax, bx = sorted(((s.a[0] - x) * sign, (s.b[0] - x) * sign))
            ay, by = sorted((s.a[1] - floor, s.b[1] - floor))
            if by - ay < 1.0 and bx - ax >= 1.0:
                (self.marks_h if s.in_block else self.h).append((ay, ax, bx))
            elif bx - ax < 1.0 and by - ay >= 1.0:
                (self.marks_v if s.in_block else self.v).append((ax, ay, by))

    def spans(self, z: float, a: float, b: float) -> bool:
        """높이 z에 a~b를 잇는 가로선이 있는가."""
        got = [(max(p, a), min(q, b)) for y, p, q in self.h if abs(y - z) <= TOL and min(q, b) > max(p, a)]
        return sum(q - p for p, q in _joined(got)) >= (b - a) - 2 * TOL

    def rises(self, x: float, lo: float, hi: float) -> bool:
        """위치 x에 lo~hi를 잇는 세로선이 있는가."""
        got = [
            (max(p, lo), min(q, hi)) for y, p, q in self.v if abs(y - x) <= TOL and min(q, hi) > max(p, lo)
        ]
        return sum(q - p for p, q in _joined(got)) >= (hi - lo) - 2 * TOL

    def lamp(self, a: float, b: float, floor: float) -> float | None:
        """조명 홈 a~b 안에서 십자로 만나는 짧은 블록 선의 높이."""
        for x, lo, hi in self.marks_v:
            if not (a < x < b and hi - lo <= LAMP_MARK and lo - 20 <= floor <= hi):
                continue
            for z, p, q in self.marks_h:
                if p < x < q and q - p <= LAMP_MARK and floor < z < hi:
                    return z
        return None


def _shelves(ln: _Lines, base: float, top: float, half: float) -> list[Shelf]:
    """우물 옆면 하나에 붙은 선반들 (아래부터)."""
    levels = sorted({round(z, 1) for z, _, _ in ln.h if base - 300 <= z < top - TOL})
    xs = sorted({round(x, 1) for x, _, _ in ln.v if MIN_TROUGH < x <= min(MAX_REACH, half)})
    out: list[Shelf] = []
    for bottom in levels:
        if out and bottom < out[-1].lip_top:
            continue
        best: Shelf | None = None
        for reach in xs:
            if not ln.spans(bottom, 0.0, reach):
                continue
            for lip_in in xs:
                if not 1.0 < reach - lip_in <= LIP_W:
                    continue
                for lip_top in (z for z, _, _ in ln.h if LIP_H[0] <= z - bottom <= LIP_H[1]):
                    if not (
                        ln.spans(lip_top, lip_in, reach)
                        and ln.rises(reach, bottom, lip_top)
                        and ln.rises(lip_in, bottom, lip_top)
                    ):
                        continue
                    for floor in levels:
                        if not bottom + 1.0 < floor < lip_top or not ln.spans(floor, 0.0, lip_in):
                            continue
                        backs = [
                            x
                            for x in xs
                            if x <= lip_in - MIN_TROUGH and ln.rises(x, floor, lip_top + LIP_H[0])
                        ]
                        back = max(backs, default=0.0)
                        lamp = ln.lamp(back, lip_in, floor)
                        cand = Shelf(bottom, floor, lip_top, reach, lip_in, back, lamp)
                        # 가장 안쪽에서 끝나는 선반, 그중 턱을 끝까지 읽은 것
                        if best is None or (reach, -lip_top, floor) < (best.reach, -best.lip_top, best.floor):
                            best = cand
        if best is not None:
            out.append(best)
    return out


def _same(a: list[Shelf], b: list[Shelf]) -> bool:
    return len(a) == len(b) and all(
        abs(p.bottom - q.bottom) <= 5 and abs(p.lip_top - q.lip_top) <= 5 and abs(p.reach - q.reach) <= 10
        for p, q in zip(a, b, strict=True)
    )


def read_coves(
    elevs: list[Elevation], rid: str, zone: Polygon, base: float, top: float
) -> tuple[list[Cove], bool]:
    """우물천장 zone의 변마다 입면 단면에서 간접조명 단을 읽는다. 두 번째 값은 입면끼리 어긋났는지.

    입면의 가로축과 직각인 두 변만 그 입면의 단면에 나온다. 마주 보는 입면이 같은 변을 그리면 서로 같은지 본다.
    """
    found: list[Cove] = []
    conflict = False
    for e in elevs:
        if e.room_id != rid or e.axis is None:
            continue
        ps = [_proj(q, e.axis) for q in zone.exterior.coords]
        p0, p1 = min(ps), max(ps)
        segs = [s for s in e.lines if max(s.a[1], s.b[1]) - e.floor > base - 300]
        for p, sign in ((p0, 1.0), (p1, -1.0)):
            x = _snap(segs, e.box[0] + p - e.start, e.floor + base + 50)
            shelves = _shelves(_Lines(segs, x, sign, e.floor), base, top, (p1 - p0) / 2)
            if not shelves:
                continue
            inward = (e.axis[0] * sign, e.axis[1] * sign)
            old = next((c for c in found if _proj(c.inward, inward) > 0.99), None)
            if old is None:
                found.append(Cove(inward, shelves))
            elif not _same(old.shelves, shelves):
                conflict = True
    return found, conflict


def _snap(segs: list[Seg], x: float, y: float) -> float:
    """우물 옆면으로 그린 세로선 위치 (없으면 평면에서 계산한 값)."""
    near = [
        s.a[0]
        for s in segs
        if not s.in_block
        and abs(s.a[0] - s.b[0]) < 1.0
        and abs(s.a[0] - x) <= POS_TOL
        and min(s.a[1], s.b[1]) <= y <= max(s.a[1], s.b[1])
    ]
    return min(near, key=lambda v: abs(v - x), default=x)


def _strip(zone: Polygon, d: Pt, a: float, b: float) -> Polygon | None:
    """zone에서 d 방향으로 잰 a~b 구간."""
    n = (-d[1], d[0])
    start = min(_proj(q, d) for q in zone.exterior.coords)
    ns = [_proj(q, n) for q in zone.exterior.coords]
    lo, hi = min(ns) - 1.0, max(ns) + 1.0
    corners = [(start + a, lo), (start + b, lo), (start + b, hi), (start + a, hi)]
    g = zone.intersection(Polygon([(s * d[0] + t * n[0], s * d[1] + t * n[1]) for s, t in corners]))
    return orient(g, sign=1.0) if isinstance(g, Polygon) and g.area > 1.0 else None


def cove_items(
    coves: list[Cove], zone: Polygon, top: float
) -> tuple[list[tuple[Polygon, float, float]], list[dict[str, Any]]]:
    """간접조명 단 → 천장 부재 (외곽, 아래, 위)와 조명 (위치·크기·회전). 조명은 단면에 기호가 있을 때만."""
    parts: list[tuple[Polygon, float, float]] = []
    lamps: list[dict[str, Any]] = []
    for c in coves:
        for i, sh in enumerate(c.shelves):
            above = c.shelves[i + 1].bottom if i + 1 < len(c.shelves) else top
            pieces = [
                (0.0, sh.reach, sh.bottom, sh.floor),
                (sh.lip_in, sh.reach, sh.floor, sh.lip_top),
            ]
            if sh.back > 0:
                pieces.append((0.0, sh.back, sh.floor, above))
            for a, b, lo, hi in pieces:
                g = _strip(zone, c.inward, a, b)
                if g is not None:
                    parts.append((g, lo, hi))
            trough = _strip(zone, c.inward, sh.back, sh.lip_in)
            if sh.lamp is None or trough is None:
                continue
            n = (-c.inward[1], c.inward[0])
            ns = [_proj(q, n) for q in trough.exterior.coords]
            mid = trough.centroid
            lamps.append(
                {
                    "kind": "cove_light",
                    "position": [round(mid.x, 1) + 0.0, round(mid.y, 1) + 0.0, round(sh.lamp, 1)],
                    "size_mm": [round(max(ns) - min(ns), 1), round((sh.lip_in - sh.back) / 2, 1)],
                    "rotation": round(math.degrees(math.atan2(n[1], n[0])) % 180.0, 3) + 0.0,
                }
            )
    return parts, lamps


def cabinet_height(elevs: list[Elevation], rid: str | None, rect: Polygon, rotation: float) -> float | None:
    """벽에 붙은 장을 그린 입면에서 그 장의 높이를 읽는다.

    장이 등진 벽을 보는 입면에, 바닥에서 올라간 양쪽 세로선과 그 위를 잇는 가로선으로 된 상자가
    평면의 장과 80% 이상 겹쳐 있으면 그 윗면. 겹쳐 그린 상자(외곽과 안쪽 판)는 가장 높은 것을 쓴다.
    """
    back = (rotation + 90.0) % 360.0
    best: float | None = None
    for e in elevs:
        if e.room_id != rid or e.axis is None or e.viewport is None:
            continue
        if abs((e.viewport.view_direction - back + 180.0) % 360.0 - 180.0) > 5.0:
            continue
        ps = [_proj(q, e.axis) for q in rect.exterior.coords]
        x0, x1 = (e.box[0] + p - e.start for p in (min(ps), max(ps)))
        ln = _Lines(e.lines, 0.0, 1.0, e.floor)
        sides = {(round(x, 1), round(hi, 1)) for x, lo, hi in ln.v if lo <= 5.0 and 150.0 <= hi <= 1200.0}
        for a, top in sides:
            for b, top2 in sides:
                if b - a < 0.5 * (x1 - x0) or abs(top - top2) > TOL or not ln.spans(top, a, b):
                    continue
                iou = (min(b, x1) - max(a, x0)) / (max(b, x1) - min(a, x0))
                if iou >= 0.8 and (best is None or top > best):
                    best = top
    return best
