"""시점 자동 초안: 가구에 파묻히지 않고 창과 넓은 쪽을 본다."""

from __future__ import annotations

import math

from shapely.geometry import Point, Polygon

from interior3d.plan_parser.cameras import draft_camera

ROOM = Polygon([(0, 0), (5000, 0), (5000, 4000), (0, 4000)])
WINDOW = {"id": "WIN-001", "type": "window", "center": [2500, 4100]}


def _heading(c: dict) -> float:
    (x, y, _), (tx, ty, _) = c["position"], c["target"]
    return math.degrees(math.atan2(ty - y, tx - x))


def test_empty_room_faces_window() -> None:
    """빈 방: 창 반대편 구석에서 창 쪽(+Y)을 보고, 목표점은 방 안."""
    c = draft_camera(ROOM, "R-001", "거실", 1, 1500, [], [], [WINDOW])
    assert c["id"] == "CAM-01" and c["position"][1] < 1000 and 20 < _heading(c) < 160
    assert ROOM.contains(Point(c["position"][:2])) and ROOM.contains(Point(c["target"][:2]))
    assert c == draft_camera(ROOM, "R-001", "거실", 1, 1500, [], [], [WINDOW])


def test_avoids_tall_cabinet_but_not_low_sofa() -> None:
    """키 큰 장이 있는 구석은 피하고, 눈높이보다 낮은 가구는 가리는 것으로 치지 않음."""
    tall = [
        {"outline": [[0, 0], [5000, 0], [5000, 700], [0, 700]], "bottom": 0, "height": 2400},
    ]
    sofa = [{"position": [2500, 2000, 0], "size": [2000, 900, 800], "rotation": 0}]
    c = draft_camera(ROOM, "R-001", "안방", 1, 1500, sofa, tall, [WINDOW])
    assert c["position"][1] >= 900
    assert draft_camera(ROOM, "R-001", "안방", 1, 1500, [], tall, [WINDOW]) == c


def test_room_full_of_furniture_still_gets_camera() -> None:
    """가구가 실을 꽉 채워도 시점은 하나 나오고 실 안에 있음."""
    wardrobe = [{"position": [2500, 2000, 0], "size": [5000, 4000, 2400], "rotation": 0}]
    c = draft_camera(ROOM, "R-001", "창고", 3, 1500, wardrobe, [], [])
    assert c["id"] == "CAM-03" and ROOM.contains(Point(c["position"][:2]))
