"""닫히지 않은 선으로 그린 가구·붙박이 읽기 (FR-13, FR-13a): 선 묶음에서 사각형을 찾는다.

회사 도면은 가구를 닫힌 폴리라인보다 낱개 선으로 그리고, 붙어 있는 가구는 변을 같이 쓰며,
벽에 붙은 변은 그리지 않기도 한다. 그래서 선이 실제로 놓인 자리를 재서 사각형을 확인한다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from shapely.geometry import MultiLineString, Polygon
from shapely.ops import unary_union

Pt = tuple[float, float]
Rect = tuple[float, float, float, float]  # 돌린 좌표계의 (x0, y0, x1, y1)

SIDE_TOL = 50.0  # 변과 선 사이 거리
SIDE_COVER = 0.8  # 변의 이 비율 넘게 선이 있어야 그려진 변


def dominant_angle(lines: Iterable[tuple[Pt, Pt]]) -> float:
    """선들의 주 방향 (0 ≤ 각도 < 90)."""
    acc: dict[float, float] = {}
    for a, b in lines:
        ang = round(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 90.0, 1) % 90.0
        acc[ang] = acc.get(ang, 0.0) + math.dist(a, b)
    return max(acc, key=lambda k: acc[k]) if acc else 0.0


def turn(p: Pt, deg: float) -> Pt:
    """원점 기준 회전."""
    a = math.radians(deg)
    return (p[0] * math.cos(a) - p[1] * math.sin(a), p[0] * math.sin(a) + p[1] * math.cos(a))


class Frame:
    """주 방향을 축에 맞춘 선 모음."""

    def __init__(self, lines: list[tuple[Pt, Pt]], angle: float) -> None:
        self.angle = angle
        self.lines = [(turn(a, -angle), turn(b, -angle)) for a, b in lines]
        self.h = [(a, b) for a, b in self.lines if abs(a[1] - b[1]) < 2.0 and abs(a[0] - b[0]) > 1.0]
        self.v = [(a, b) for a, b in self.lines if abs(a[0] - b[0]) < 2.0 and abs(a[1] - b[1]) > 1.0]

    def corners(self, r: Rect) -> list[Pt]:
        """사각형 꼭짓점 (도면 좌표)."""
        x0, y0, x1, y1 = r
        return [turn(p, self.angle) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]

    def coverage(self, r: Rect, tol: float = SIDE_TOL) -> list[float]:
        """네 변(아래, 위, 왼쪽, 오른쪽)에 실제로 선이 놓인 비율."""
        x0, y0, x1, y1 = r
        out = []
        for y in (y0, y1):
            ivs = [(min(a[0], b[0]), max(a[0], b[0])) for a, b in self.h if abs((a[1] + b[1]) / 2 - y) <= tol]
            out.append(_covered(ivs, x0, x1))
        for x in (x0, x1):
            ivs = [(min(a[1], b[1]), max(a[1], b[1])) for a, b in self.v if abs((a[0] + b[0]) / 2 - x) <= tol]
            out.append(_covered(ivs, y0, y1))
        return out


def _covered(ivs: list[tuple[float, float]], lo: float, hi: float) -> float:
    if hi - lo <= 0:
        return 0.0
    total, cur = 0.0, lo
    for a, b in sorted(ivs):
        a, b = max(a, cur), min(b, hi)
        if b > a:
            total += b - a
            cur = b
    return total / (hi - lo)


def _levels(vals: Iterable[float]) -> list[float]:
    out: list[float] = []
    for v in sorted(vals):
        if not out or v - out[-1] > 2.0:
            out.append(v)
    return out


def rect_with_size(
    frame: Frame, w: float, d: float, near: Pt, reach: float, tol: float = 0.05
) -> Rect | None:
    """치수 문자와 크기가 같고 네 변이 그려진 사각형 중 문자에서 가장 가까운 것."""
    p = turn(near, -frame.angle)
    xs = _levels(a[0] for a, _ in frame.v)
    ys = _levels(a[1] for a, _ in frame.h)
    best: tuple[float, float, Rect] | None = None
    for sw, sd in {(w, d), (d, w)}:
        pairs_x = [(a, b) for a in xs for b in xs if abs((b - a) - sw) <= tol * sw]
        pairs_y = [(a, b) for a in ys for b in ys if abs((b - a) - sd) <= tol * sd]
        for x0, x1 in pairs_x:
            for y0, y1 in pairs_y:
                dx = max(x0 - p[0], 0.0, p[0] - x1)
                dy = max(y0 - p[1], 0.0, p[1] - y1)
                dist = math.hypot(dx, dy)
                if dist > reach:
                    continue
                r = (x0, y0, x1, y1)
                if min(frame.coverage(r, 5.0)) < SIDE_COVER:
                    continue
                off = abs((x1 - x0) - sw) + abs((y1 - y0) - sd)
                center = math.hypot((x0 + x1) / 2 - p[0], (y0 + y1) / 2 - p[1])
                key = (round(dist), off + center / 1000.0)
                if best is None or key < best[:2]:
                    best = (*key, r)
    return best[2] if best else None


def cells(lines: list[tuple[Pt, Pt]]) -> list[Polygon]:
    """선으로 둘러싸인 칸들. 5mm 이내로 어긋난 끝은 이어진 것으로 본다."""
    if not lines:
        return []
    solid = unary_union(MultiLineString([[a, b] for a, b in lines]).buffer(3.0, cap_style="square"))
    parts = [solid] if isinstance(solid, Polygon) else list(solid.geoms)
    out = []
    for g in parts:
        for ring in g.interiors:
            c = Polygon(ring).buffer(3.0, join_style="mitre")
            if isinstance(c, Polygon) and c.area > 0:
                out.append(c)
    return out
