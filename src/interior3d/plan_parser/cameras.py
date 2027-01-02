"""시점 자동 초안: 실마다 1개. 가구·붙박이에 파묻히지 않고 실이 가장 넓게 보이는 구석을 고른다."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from interior3d.common.ids import make_id

LENS_MM = 20
STEP_DEG = 5
REACH_MM = 8000.0  # 이보다 먼 곳은 더 넓게 보인다고 치지 않음
WALL_GAP_MM = (350.0, 200.0, 50.0)  # 카메라와 벽 사이. 좁은 실은 차례로 줄여 본다
OBJECT_GAP_MM = 200.0
TARGET_DROP_MM = 200.0
WINDOW_BONUS = 1.2


def _blocks(eye: float, furniture: list[dict[str, Any]], builtins: list[dict[str, Any]]) -> list[Polygon]:
    """눈높이를 가리는 가구·붙박이의 평면 외곽."""
    out = []
    for f in furniture:
        w, d, h = f.get("size") or (500, 500, 500)
        x, y, z = f["position"]
        if f.get("mount") == "ceiling" or not z <= eye <= z + h:
            continue
        a = math.radians(f.get("rotation", 0.0))
        c, s = math.cos(a), math.sin(a)
        corners = ((-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2))
        out.append(Polygon([(x + u * c - v * s, y + u * s + v * c) for u, v in corners]))
    out += [Polygon(b["outline"]) for b in builtins if b["bottom"] <= eye <= b["bottom"] + b["height"]]
    return [p.buffer(0) for p in out if p.area > 1.0]


def _corners(free: Any) -> list[tuple[float, float]]:
    """카메라를 둘 수 있는 영역의 꼭짓점 (작은 굴곡은 무시)."""
    parts = [p for p in getattr(free, "geoms", [free]) if isinstance(p, Polygon) and not p.is_empty]
    return sorted(
        {(round(x, 1), round(y, 1)) for p in parts for x, y in list(p.simplify(50).exterior.coords)[:-1]}
    )


def draft_camera(
    room: Polygon,
    room_id: str,
    name: str,
    number: int,
    eye: float,
    furniture: list[dict[str, Any]],
    builtins: list[dict[str, Any]],
    openings: list[dict[str, Any]],
) -> dict[str, Any]:
    """실 하나의 시점 초안. 창이 보이면 조금 더 좋은 시점으로 친다."""
    blocks = [b for b in _blocks(eye, furniture, builtins) if b.intersects(room)]
    solid = unary_union(blocks) if blocks else Polygon()
    spots: list[tuple[float, float]] = []
    for gap in WALL_GAP_MM:
        spots = _corners(room.buffer(-gap).difference(solid.buffer(OBJECT_GAP_MM)))
        if spots:
            break
    if not spots:  # 가구가 실을 꽉 채움: 실 가운데에 두고 ④의 SCENE-021 경고에 맡긴다
        c = room.representative_point()
        spots = [(round(c.x, 1), round(c.y, 1))]
    open_space = room.difference(solid)
    windows = [
        o["center"] for o in openings if o["type"] == "window" and room.distance(Point(o["center"])) < 300
    ]
    half = int(math.degrees(math.atan(18.0 / LENS_MM)) // STEP_DEG)
    headings = range(0, 360, STEP_DEG)
    best: tuple[float, tuple[float, float], int, float] | None = None
    for spot in spots:
        depth = [_sight(open_space, spot, h) for h in headings]
        n = len(depth)
        for i, h in enumerate(headings):
            score = sum(depth[(i + k) % n] ** 2 for k in range(-half, half + 1))
            if any(_turn(spot, w, h) <= half * STEP_DEG for w in windows):
                score *= WINDOW_BONUS
            if best is None or score > best[0] * (1 + 1e-9):
                best = (score, spot, h, depth[i])
    assert best is not None
    _, (x, y), h, reach = best
    a = math.radians(h)
    d = max(reach * 0.9, 500.0)
    return {
        "id": make_id("camera", number),
        "name": f"{name} 전체",
        "room_id": room_id,
        "position": [x, y, eye],
        "target": [round(x + math.cos(a) * d, 1), round(y + math.sin(a) * d, 1), eye - TARGET_DROP_MM],
        "lens_mm": LENS_MM,
    }


def _sight(space: Any, spot: tuple[float, float], heading: float) -> float:
    """spot에서 heading 쪽으로 막히지 않고 보이는 거리."""
    a = math.radians(heading)
    end = (spot[0] + math.cos(a) * REACH_MM, spot[1] + math.sin(a) * REACH_MM)
    seen = LineString([spot, end]).intersection(space)
    for part in getattr(seen, "geoms", [seen]):
        if isinstance(part, LineString) and not part.is_empty and part.distance(Point(spot)) < 1.0:
            return part.length
    return 0.0


def _turn(spot: tuple[float, float], point: list[float], heading: float) -> float:
    """heading에서 point 쪽으로 돌려야 하는 각도 (도, 절댓값)."""
    b = math.degrees(math.atan2(point[1] - spot[1], point[0] - spot[0]))
    return abs((b - heading + 180.0) % 360.0 - 180.0)
