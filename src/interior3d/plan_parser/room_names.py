"""실 이름표 (FR-12): 평면 바깥에 이름과 면적을 적은 표를 방에 연결하고, 발코니를 알아본다.

실제 도면 1은 평면도 시트의 뷰포트 둘레에 `대회의실 / 19.66㎡` 표를 놓고 지시선 없이 방 옆에 둔다.
그래서 적힌 면적과 계산 면적, 표와 방의 거리로 짝을 찾는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from shapely.geometry import LineString, Point, Polygon

from interior3d.common.warnings import Notices
from interior3d.plan_parser.reader import TextRec, ViewportRec

Pt = tuple[float, float]
AREA_M2 = re.compile(r"(\d+(?:\.\d+)?)\s*(?:㎡|m²|m2)")
NUMBERED = re.compile(r"^(.*?)(\d+(?:\s*,\s*\d+)+)$")
AREA_TOL = 0.12  # 짝으로 인정할 면적 차이
AREA_NOTE = 0.05  # 이보다 다르면 PLAN-023
DIST_SCALE = 20_000.0  # 거리 20m = 면적 100% 차이와 같은 벌점
DEFAULT_ROOM_WORDS = (
    "실 방 룸 홀 복도 현관 주방 거실 부엌 발코니 베란다 테라스 창고 욕실 리셉션 라운지 로비 서재 "
    "팬트리 공용 카운터 다이닝 드레스 화장실"
).split()


@dataclass
class Tag:
    """이름표 하나."""

    name: str
    area: float  # ㎡
    pos: Pt  # 모형 좌표


def is_room_word(text: str, words: list[str] | None = None) -> bool:
    """방 이름처럼 보이는 문자인가 (가구·설비 이름과 구분)."""
    return any(text.strip().endswith(w) or text.strip().startswith(w) for w in words or DEFAULT_ROOM_WORDS)


def area_tags(texts: list[TextRec], vp: ViewportRec) -> list[Tag]:
    """뷰포트 밖에 이름과 면적이 위아래로 적힌 표."""
    out: list[Tag] = []
    for t in texts:
        m = AREA_M2.search(t.text)
        if not m or _inside(t.pos, vp):
            continue
        reach = 4.0 * max(t.height, 50.0)
        above = [
            (o.pos[1] - t.pos[1], o)
            for o in texts
            if o is not t
            and 0 < o.pos[1] - t.pos[1] <= reach
            and abs(o.pos[0] - t.pos[0]) <= 2.5 * reach
            and not AREA_M2.search(o.text)
        ]
        if not above:
            continue
        name = min(above, key=lambda x: x[0])[1].text.strip()
        pos, area = vp.to_model(t.pos), float(m.group(1))
        many = NUMBERED.match(name)
        if many:  # `어쏘방1,2` = 같은 크기의 방 둘
            out.extend(
                Tag(f"{many.group(1).strip()} {k.strip()}", area, pos) for k in many.group(2).split(",")
            )
        else:
            out.append(Tag(name, area, pos))
    return out


def _inside(p: Pt, vp: ViewportRec) -> bool:
    return abs(p[0] - vp.center[0]) <= vp.width / 2 and abs(p[1] - vp.center[1]) <= vp.height / 2


def match_tags(tags: list[Tag], rooms: dict[str, Polygon], notices: Notices) -> dict[str, str]:
    """이름표 → 방. 한 방이 표 두 개 면적의 합이면(벽 없이 이어진 공간) 이름을 함께 적는다."""
    cands = []
    for i, t in enumerate(tags):
        for rid, poly in rooms.items():
            off = abs(poly.area / 1e6 - t.area) / t.area
            if off <= AREA_TOL:
                cands.append((off + poly.distance(Point(t.pos)) / DIST_SCALE, i, rid))
    got: dict[int, str] = {}
    for _, i, rid in sorted(cands):
        if i not in got and rid not in got.values():
            got[i] = rid
    names = {}
    # 번호를 나눠 쓴 방(`어쏘방 1`, `어쏘방 2`)은 왼쪽 위부터 번호 순서대로
    for i, rid in got.items():
        twins = [j for j in got if tags[j].pos == tags[i].pos]
        order = sorted((got[j] for j in twins), key=lambda r: (rooms[r].centroid.x, -rooms[r].centroid.y))
        names[order[twins_index(twins, i, tags)]] = tags[i].name
        off = abs(rooms[rid].area / 1e6 - tags[i].area) / tags[i].area
        if off > AREA_NOTE:
            _area_note(tags[i].name, tags[i].area, rooms[rid].area / 1e6, rid, notices)
    left = [i for i in range(len(tags)) if i not in got]
    pairs = []
    for x, i in enumerate(left):
        for j in left[x + 1 :]:
            total = tags[i].area + tags[j].area
            for rid, poly in rooms.items():
                off = abs(poly.area / 1e6 - total) / total
                if rid not in names and off <= AREA_TOL:
                    pairs.append((off, i, j, rid))
    done: set[int] = set()
    for _, i, j, rid in sorted(pairs):
        if i in done or j in done or rid in names:
            continue
        names[rid] = "·".join(tags[k].name for k in sorted((i, j), key=lambda k: -tags[k].area))
        done |= {i, j}
    for i in left:
        if i not in done:
            notices.add(
                "PLAN-024",
                "warn",
                f"평면 바깥의 실 이름표 '{tags[i].name}'({tags[i].area:g}㎡)와 면적이 맞는 방을 찾지 못했습니다.",
            )
    return names


def twins_index(twins: list[int], i: int, tags: list[Tag]) -> int:
    """같은 표에서 나온 이름들 가운데 몇 번째인가."""
    return sorted(twins, key=lambda k: tags[k].name).index(i)


def _area_note(name: str, drawn: float, got: float, rid: str, notices: Notices) -> None:
    notices.add(
        "PLAN-023",
        "info",
        f"{name}: 도면에 적힌 면적({drawn:g}㎡)과 계산 면적({got:.2f}㎡)이 5% 넘게 다릅니다.",
        rid,
    )


def balconies(rooms: dict[str, Polygon], openings: list[dict[str, Any]]) -> set[str]:
    """바깥으로 난 창과 다른 실 쪽으로 난 창이 함께 있고 바깥 창이 긴 변의 절반을 넘는 방 = 발코니 모양."""
    outer: dict[str, float] = {}
    inner: set[str] = set()
    for o in openings:
        if o["type"] != "window":
            continue
        c = Point(o["center"])
        near = sorted((p.distance(c), rid) for rid, p in rooms.items() if p.distance(c) <= 400.0)
        if len(near) == 1:
            outer[near[0][1]] = outer.get(near[0][1], 0.0) + o["width"]
        elif len(near) >= 2:
            inner |= {rid for _, rid in near[:2]}
    out = set()
    for rid, width in outer.items():
        if rid not in inner:
            continue
        r = list(rooms[rid].minimum_rotated_rectangle.exterior.coords)
        sides = sorted(LineString([r[k], r[k + 1]]).length for k in range(2))
        if width >= 0.5 * sides[1]:
            out.add(rid)
    return out
