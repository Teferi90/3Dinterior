"""입면 짝짓기 (FR-16·17): 입면 시트의 입면 묶음 + 위·아래 회전 뷰포트 → 보는 방향, 벽, 천장고, 문·창 높이.

회사 도면(실제 도면 2)에서 확인한 모습:
- 입면 시트 하나 = 실 하나. 도면틀 안에 입면 4개(A~D), 각 입면 위 또는 아래(도면틀 밖일 수 있음)에
  그 벽 방향으로 돌린 평면 뷰포트 (0°, 90°, 180°, 270°)
- 뷰포트의 종이 위쪽이 보는 방향이고, 종이 가로축이 입면의 가로축과 같다 (축척 1:1)
- 입면 외곽은 바닥선(가장 아래 긴 가로선)과 천장선(가장 위 긴 가로선)
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from shapely.geometry import LineString, Point, Polygon, box
from shapely.strtree import STRtree

from interior3d.common.ids import make_id
from interior3d.common.warnings import Notices
from interior3d.plan_parser.reader import PolyRec, Seg, SpaceData, ViewportRec
from interior3d.plan_parser.sheets import Sheet

Pt = tuple[float, float]
CLUSTER_GAP = 200.0  # 입면 도형 묶음 거리
MIN_ELEV_W, MIN_ELEV_H = 500.0, 1500.0
MAX_VP_GAP = 6000.0  # 입면 묶음과 뷰포트 사이 세로 거리 (실제 도면 2: 약 4,100~4,400)
POS_TOL = 50.0  # 입면 문·창과 평면 문·창 가로 위치 (FR-16)
WALL_FACE_ANGLE = 20.0
JAMB_MIN = 600.0  # 창 세로틀로 볼 가장 짧은 세로선
LEVEL_TOL = 30.0  # 양쪽 세로틀 아래 끝과 그 사이 가로선의 높이 차이
STEP_MIN = 100.0  # 이보다 높이 솟아야 우물천장으로 봄
WINDOW_DEPTH = 400.0  # 실 벽면에서 창 중심까지 거리 (벽 두께 안)
NOT_DRAWN_ROLES = {"label_text", "sheet_frame"}
FINISH_WORDS = ("마감",)


@dataclass
class Elevation:
    """입면 하나."""

    sheet: Sheet
    box: tuple[float, float, float, float]
    floor: float
    ceiling: float
    segs: list[Seg]
    polys: list[PolyRec]
    lines: list[Seg] = field(
        default_factory=list
    )  # 입면 범위 안의 모든 레이어 선 (창이 가구 레이어에 있기도 함)
    viewport: ViewportRec | None = None
    face: str = ""
    room_id: str | None = None
    wall_ids: list[str] = field(default_factory=list)
    axis: Pt | None = None  # 종이 가로축의 모형 방향 (방과 짝지은 입면만)
    start: float = 0.0  # 입면 왼쪽 끝의 axis 위 좌표

    @property
    def height(self) -> float:
        return self.ceiling - self.floor


def _clusters(segs: list[Seg]) -> list[list[Seg]]:
    geoms = [LineString([s.a, s.b]) for s in segs]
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
        for j in tree.query(g.buffer(CLUSTER_GAP)):
            j = int(j)
            if j != i and g.distance(geoms[j]) <= CLUSTER_GAP:
                a, b = find(i), find(j)
                if a != b:
                    parent[a] = b
    groups: dict[int, list[Seg]] = {}
    for i, s in enumerate(segs):
        groups.setdefault(find(i), []).append(s)
    return list(groups.values())


def _floor_ceiling(segs: list[Seg], bx: tuple[float, float, float, float]) -> tuple[float, float]:
    """가장 아래·위의 긴 가로선 (묶음 폭의 절반 이상)."""
    width = bx[2] - bx[0]
    longs = [
        (s.a[1] + s.b[1]) / 2
        for s in segs
        if abs(s.a[1] - s.b[1]) < 1.0 and abs(s.a[0] - s.b[0]) >= 0.5 * width
    ]
    if len(longs) >= 2 and max(longs) - min(longs) >= MIN_ELEV_H:
        return min(longs), max(longs)
    return bx[1], bx[3]


def find_elevations(
    sheets: list[Sheet], layouts: dict[str, SpaceData], opening_roles: set[str]
) -> list[Elevation]:
    """입면 시트마다 입면 묶음을 찾고 뷰포트를 붙인다 (FR-16 2·3)."""
    out: list[Elevation] = []
    for sh in sheets:
        if sh.kind != "elevation":
            continue
        space = layouts[sh.layout]
        f = sh.frame
        frame = box(*f)
        segs = [
            s
            for s in space.segments
            if s.role == "elevation"
            and s.length > 0
            and frame.contains(Point(s.a))
            and frame.contains(Point(s.b))
        ]
        groups = _clusters(segs)
        boxes = []
        for group in groups:
            xs = [c for s in group for c in (s.a[0], s.b[0])]
            ys = [c for s in group for c in (s.a[1], s.b[1])]
            boxes.append((min(xs), min(ys), max(xs), max(ys)))
        # 다른 입면 외곽 안에 들어 있는 묶음(입면 안의 문·창 사각형)은 그 입면에 합친다
        for i, bi in enumerate(boxes):
            host = [
                j
                for j, bj in enumerate(boxes)
                if j != i
                and (bj[2] - bj[0]) * (bj[3] - bj[1]) > (bi[2] - bi[0]) * (bi[3] - bi[1])
                and bj[0] - 1 <= bi[0]
                and bi[2] <= bj[2] + 1
                and bj[1] - 1 <= bi[1]
                and bi[3] <= bj[3] + 1
            ]
            if host:
                j = min(host, key=lambda j: (boxes[j][2] - boxes[j][0]) * (boxes[j][3] - boxes[j][1]))
                groups[j] = groups[j] + groups[i]
                groups[i] = []
        elevs = []
        for group in groups:
            if not group:
                continue
            xs = [c for s in group for c in (s.a[0], s.b[0])]
            ys = [c for s in group for c in (s.a[1], s.b[1])]
            bx = (min(xs), min(ys), max(xs), max(ys))
            if bx[2] - bx[0] < MIN_ELEV_W or bx[3] - bx[1] < MIN_ELEV_H:
                continue
            floor, ceiling = _floor_ceiling(group, bx)
            area = box(*bx).buffer(5)
            polys = [
                p
                for p in space.polys
                if (p.role == "elevation" or p.role in opening_roles)
                and not p.hatch
                and area.contains(Polygon(p.points).centroid)
            ]
            lines = [
                s
                for s in space.segments
                if s.role not in NOT_DRAWN_ROLES
                and s.length > 0
                and area.contains(Point((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2))
            ]
            elevs.append(Elevation(sh, bx, floor, ceiling, group, polys, lines))
        # 뷰포트: 가로로 겹치고 세로로 가장 가까운 것 (하나씩)
        pairs = []
        for k, e in enumerate(elevs):
            for v in sh.viewports:
                vx0, vx1 = v.center[0] - v.width / 2, v.center[0] + v.width / 2
                vy0, vy1 = v.center[1] - v.height / 2, v.center[1] + v.height / 2
                ov = min(vx1, e.box[2]) - max(vx0, e.box[0])
                if ov < 0.5 * min(v.width, e.box[2] - e.box[0]):
                    continue
                gap = max(vy0 - e.box[3], e.box[1] - vy1, 0.0)
                if gap <= MAX_VP_GAP and not (vy0 < e.box[3] and vy1 > e.box[1]):
                    pairs.append((gap, k, id(v), v))
        used_e, used_v = set(), set()
        for _gap, k, vid, v in sorted(pairs, key=lambda x: x[:3]):
            if k in used_e or vid in used_v:
                continue
            elevs[k].viewport = v
            used_e.add(k)
            used_v.add(vid)
        elevs.sort(key=lambda e: (-round(e.box[3] / 1000), e.box[0]))
        letters = iter("ABCDEFGHIJKLMNOP")
        for e in elevs:
            e.face = _face_letter(e, space) or next(letters)
        out.extend(elevs)
    return out


def _face_letter(e: Elevation, space: SpaceData) -> str:
    near = [
        t
        for t in space.texts
        if re.fullmatch(r"[A-H]", t.text.strip())
        and e.box[0] - 600 <= t.pos[0] <= e.box[2] + 600
        and e.box[1] - 1000 <= t.pos[1] <= e.box[3] + 1000
    ]
    if not near:
        return ""
    cx = (e.box[0] + e.box[2]) / 2
    return min(near, key=lambda t: abs(t.pos[0] - cx) + abs(t.pos[1] - e.box[3])).text.strip()


def _angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def _model_interval(e: Elevation, x0: float, x1: float) -> tuple[Pt, Pt]:
    v = e.viewport
    assert v is not None
    y = v.center[1]
    return v.to_model((x0, y)), v.to_model((x1, y))


def _proj(p: Pt, u: Pt) -> float:
    return p[0] * u[0] + p[1] * u[1]


def apply_elevations(
    elevs: list[Elevation],
    rooms: list[dict[str, Any]],
    room_polys: dict[str, Polygon],
    walls: dict[str, Polygon],
    openings: list[dict[str, Any]],
    notices: Notices,
) -> tuple[list[dict[str, Any]], dict[str, list[float]], list[dict[str, Any]]]:
    """입면 → 장면 명세 elevations, 실별 천장고 목록, 입면 마감 메모. 문·창 높이는 openings를 직접 고친다."""
    by_name = {}
    for r in rooms:
        by_name.setdefault(r["name"], r["id"])
    heights: dict[str, list[float]] = {}
    out: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    for n, e in enumerate(elevs, start=1):
        eid = make_id("elevation", n)
        rn, title = e.sheet.room_name, e.sheet.title
        sheet_title = (title if rn and rn in title else " ".join(x for x in (rn, title) if x)) or "입면도"
        item: dict[str, Any] = {"id": eid, "sheet": sheet_title, "face": e.face, "matched": False}
        if e.viewport is None:
            item["view_direction"] = 0
            notices.add(
                "PLAN-042",
                "warn",
                f"'{sheet_title}' 시트의 {e.face} 입면 위·아래에서 평면 뷰포트를 찾지 못해 벽과 짝짓지 못했습니다. "
                "이 입면의 높이는 쓰지 않았습니다.",
                eid,
            )
            out.append(item)
            continue
        v = e.viewport
        direction = v.view_direction
        item["view_direction"] = round(direction, 3)
        item["matched_by"] = "viewport"
        rid = by_name.get(e.sheet.room_name) if e.sheet.room_name else None
        if rid is None:
            rid = room_seen_by(e.sheet.viewports, room_polys)
        if rid is None:
            item["floor_to_ceiling"] = round(e.height, 1)
            out.append(item)
            continue
        item["room_id"] = rid
        e.room_id = rid
        a, b = _model_interval(e, e.box[0], e.box[2])
        u = v.model_dir((1.0, 0.0))
        lo, hi = sorted((_proj(a, u), _proj(b, u)))
        poly = room_polys[rid]
        wall_ids = _facing_walls(poly, walls, u, direction, lo, hi)
        if not wall_ids:
            # 뷰포트가 평면의 다른 곳을 비추면(실제 도면 2 남편방 A) 실의 폭이 입면 폭과 같을 때만 실 끝에 맞춘다
            ps = [_proj(q, u) for q in poly.exterior.coords]
            if abs((max(ps) - min(ps)) - (hi - lo)) <= POS_TOL:
                lo, hi = min(ps), max(ps)
                wall_ids = _facing_walls(poly, walls, u, direction, lo, hi)
        e.wall_ids = sorted(wall_ids)
        e.axis, e.start = u, lo
        _match_openings(e, eid, u, openings, notices)
        _match_line_windows(e, u, direction, lo, poly, openings)
        item["wall_ids"] = e.wall_ids
        item["matched"] = bool(e.wall_ids)
        item["floor_to_ceiling"] = round(e.height, 1)
        heights.setdefault(rid, []).append(round(e.height, 1))
        notes.extend(_finish_notes(e, rid, layouts_text(e)))
        out.append(item)
    _share_stacked_windows(openings)
    return out, heights, notes


def _facing_walls(
    poly: Polygon, walls: dict[str, Polygon], u: Pt, direction: float, lo: float, hi: float
) -> list[str]:
    """실 외곽에서 보는 방향을 향하고 입면 구간 [lo, hi]에 걸친 변에 닿은 벽."""
    wall_ids: list[str] = []
    pts = list(poly.exterior.coords)[:-1]
    for i, p in enumerate(pts):
        q = pts[(i + 1) % len(pts)]
        dx, dy = q[0] - p[0], q[1] - p[1]
        if math.hypot(dx, dy) < 50:
            continue
        normal = math.degrees(math.atan2(-dx, dy)) % 360.0  # 반시계 외곽의 바깥 방향
        if _angle_diff(normal, direction) > WALL_FACE_ANGLE:
            continue
        e0, e1 = sorted((_proj(p, u), _proj(q, u)))
        if min(e1, hi) - max(e0, lo) < 100:
            continue
        edge = LineString([p, q])
        for wid, wpoly in walls.items():
            if wid not in wall_ids and wpoly.buffer(1.0).intersection(edge).length > 100:
                wall_ids.append(wid)
    return wall_ids


def viewport_region(v: ViewportRec) -> Polygon:
    """뷰포트가 보여 주는 모형 영역 (회전 반영)."""
    hw, hh = v.width / 2, v.height / 2
    return Polygon(
        [
            v.to_model((v.center[0] + sx * hw, v.center[1] + sy * hh))
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
    )


def room_seen_by(viewports: list[ViewportRec], rooms: dict[str, Polygon]) -> str | None:
    """입면 시트의 실: 뷰포트 보기 중심이 가장 많이 들어간 실. 중심이 어느 실에도 없으면
    뷰포트가 보여 주는 모형 영역과 가장 많이 겹치는 실."""
    votes: dict[str, int] = {}
    overlap: dict[str, float] = {}
    for v in viewports:
        c = Point(v.to_model(v.center))
        reg = viewport_region(v)
        for rid, poly in rooms.items():
            if poly.contains(c):
                votes[rid] = votes.get(rid, 0) + 1
            a = poly.intersection(reg).area
            if a > 0:
                overlap[rid] = overlap.get(rid, 0.0) + a
    if votes:
        return max(votes, key=lambda r: (votes[r], overlap.get(r, 0.0)))
    return max(overlap.items(), key=lambda kv: kv[1])[0] if overlap else None


def layouts_text(e: Elevation) -> list[tuple[Pt, str]]:
    """입면 범위 안의 문자 (시트에 모아 둔 문자에서)."""
    b = e.box
    return [
        (t.pos, t.text)
        for t in e.sheet.texts
        if b[0] - 300 <= t.pos[0] <= b[2] + 300 and b[1] - 300 <= t.pos[1] <= b[3] + 300
    ]


def _match_openings(e: Elevation, eid: str, u: Pt, openings: list[dict[str, Any]], notices: Notices) -> None:
    targets = [o for o in openings if o["wall_id"] in e.wall_ids]
    h = e.height
    for p in e.polys:
        xs, ys = [q[0] for q in p.points], [q[1] for q in p.points]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        if (x1 - x0) * (y1 - y0) >= 0.8 * (e.box[2] - e.box[0]) * h:
            continue  # 입면 외곽
        bottom, top, width = y0 - e.floor, y1 - e.floor, x1 - x0
        if bottom <= 30 and 1500 <= top <= h - 10 and 500 <= width <= 2600:
            kind = "door"
        elif bottom >= 100 and top - bottom >= 300 and top <= h + 1 and width >= 300:
            kind = "window"
        else:
            continue
        a, b = _model_interval(e, x0, x1)
        mid = (_proj(a, u) + _proj(b, u)) / 2
        cands = [
            o for o in targets if o["type"] == kind and abs(_proj(tuple(o["center"]), u) - mid) <= POS_TOL
        ]
        if not cands:
            notices.add(
                "PLAN-043",
                "warn",
                f"{eid} 입면의 {'문' if kind == 'door' else '창'}(폭 {width:.0f}mm)과 같은 위치(±{POS_TOL:.0f}mm)의 "
                f"평면 {'문' if kind == 'door' else '창'}을 찾지 못했습니다.",
                eid,
            )
            continue
        o = min(cands, key=lambda o: abs(_proj(tuple(o["center"]), u) - mid))
        if kind == "door":
            o["sill_height"] = 0
            o["head_height"] = round(top, 1)
        else:
            o["sill_height"] = round(max(bottom, 0.0), 1)
            o["head_height"] = round(top, 1)
        o["height_source"] = "elevation"


def _joined(items: list[tuple[float, float]], gap: float = 2.0) -> list[tuple[float, float]]:
    """이어진 구간을 합친다."""
    out: list[tuple[float, float]] = []
    for a, b in sorted(items):
        if out and a <= out[-1][1] + gap:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _window_frame(e: Elevation, x0: float, x1: float) -> tuple[float, float] | None:
    """종이 좌표 x0~x1에 낱선으로 그린 창틀의 (아래, 위) 높이. 양쪽 세로틀과 그 사이 아래 가로선이 모두 있어야 한다."""
    by_x: dict[float, list[tuple[float, float]]] = {}
    levels: list[tuple[float, float, float]] = []
    for s in e.lines:
        ax, bx = sorted((s.a[0], s.b[0]))
        ay, by = sorted((s.a[1], s.b[1]))
        if bx - ax < 1.0:
            if min(abs(ax - x0), abs(ax - x1)) <= POS_TOL:
                by_x.setdefault(round(ax), []).append((ay - e.floor, by - e.floor))
        elif by - ay < 1.0:
            levels.append((ay - e.floor, ax, bx))
    jambs = [(x, lo, hi) for x, spans in by_x.items() for lo, hi in _joined(spans) if hi - lo >= JAMB_MIN]
    found: list[tuple[float, float, float]] = []
    for lx, llo, lhi in jambs:
        for rx, rlo, rhi in jambs:
            if abs(lx - x0) > POS_TOL or abs(rx - x1) > POS_TOL or abs(llo - rlo) > LEVEL_TOL:
                continue
            bottom, top = max(llo, rlo), min(lhi, rhi)
            spans = [
                (max(a, lx), min(b, rx))
                for y, a, b in levels
                if abs(y - bottom) <= LEVEL_TOL and min(b, rx) > max(a, lx)
            ]
            if top - bottom < JAMB_MIN or sum(b - a for a, b in _joined(spans)) < 0.8 * (rx - lx):
                continue
            found.append((abs(lx - x0) + abs(rx - x1), bottom, top))
    if not found:
        return None
    _, bottom, top = min(found)
    return (0.0 if bottom <= LEVEL_TOL else bottom), min(top, e.height)


def _match_line_windows(
    e: Elevation, u: Pt, direction: float, lo: float, room: Polygon, openings: list[dict[str, Any]]
) -> None:
    """낱선으로 그린 창 (FR-16): 평면 창의 양 끝 위치에서 입면의 창틀을 찾아 높이를 읽는다.

    바닥까지 내려오는 발코니 창도 읽는다. 창이 실 외곽의 벽보다 바깥에 있을 수 있어 벽 번호 대신 위치로 찾는다.
    """
    d = (math.cos(math.radians(direction)), math.sin(math.radians(direction)))
    for o in openings:
        if o["type"] != "window" or o["height_source"] != "default":
            continue
        if _angle_diff(2 * o["rotation"], 2 * (direction + 90.0)) > 2 * WALL_FACE_ANGLE:
            continue
        c = Point(o["center"])
        near = room.exterior.interpolate(room.exterior.project(c))
        depth = _proj((c.x - near.x, c.y - near.y), d)
        if not -1.0 <= depth <= WINDOW_DEPTH or c.distance(near) > WINDOW_DEPTH:
            continue
        mid = e.box[0] + _proj((c.x, c.y), u) - lo
        frame = _window_frame(e, mid - o["width"] / 2, mid + o["width"] / 2)
        if frame is None:
            continue
        o["sill_height"], o["head_height"] = round(frame[0], 1), round(frame[1], 1)
        o["height_source"] = "elevation"
        if o["wall_id"] not in e.wall_ids:
            e.wall_ids = sorted([*e.wall_ids, o["wall_id"]])


def _share_stacked_windows(openings: list[dict[str, Any]]) -> None:
    """덧벽에 난 창 자리처럼 입면에서 읽은 창 바로 앞뒤에 겹친 창은 같은 높이를 쓴다."""
    wins = [o for o in openings if o["type"] == "window"]
    read = [o for o in wins if o["height_source"] == "elevation"]
    for o in wins:
        if o["height_source"] != "default":
            continue
        t = math.radians(o["rotation"])
        u, n = (math.cos(t), math.sin(t)), (-math.sin(t), math.cos(t))
        for r in read:
            if _angle_diff(2 * o["rotation"], 2 * r["rotation"]) > 2:
                continue
            delta = (o["center"][0] - r["center"][0], o["center"][1] - r["center"][1])
            inside = abs(_proj(delta, u)) <= abs(o["width"] - r["width"]) / 2 + POS_TOL
            if inside and abs(_proj(delta, n)) <= WINDOW_DEPTH:
                o["sill_height"], o["head_height"] = r["sill_height"], r["head_height"]
                o["height_source"] = "elevation"
                break


def ceiling_step(elevs: list[Elevation], rid: str, zone: Polygon, base: float) -> float | None:
    """입면의 천장선 위로 솟은 상자 중 zone(우물천장 외곽)과 가로 위치·폭이 맞는 것의 윗면 높이.

    상자 = 천장선 가까이에서 올라가는 양쪽 세로선과 그 위 끝을 잇는 가로선. 맞는 입면이 없거나 값이 서로 다르면 None.
    """
    found: set[float] = set()
    for e in elevs:
        if e.room_id != rid or e.axis is None:
            continue
        ps = [_proj(q, e.axis) for q in zone.exterior.coords]
        x0, x1 = (e.box[0] + p - e.start for p in (min(ps), max(ps)))
        sides: list[dict[float, None]] = [{}, {}]
        for s in e.segs:
            lo, hi = sorted((s.a[1] - e.floor, s.b[1] - e.floor))
            if abs(s.a[0] - s.b[0]) >= 1.0 or hi < base + STEP_MIN or lo > base + STEP_MIN:
                continue
            for side, x in zip(sides, (x0, x1), strict=True):
                if abs(s.a[0] - x) <= POS_TOL:
                    side[round(hi, 1)] = None
        for top in sides[0]:
            if not any(abs(top - t) <= 2.0 for t in sides[1]):
                continue
            spans = [
                (max(min(s.a[0], s.b[0]), x0), min(max(s.a[0], s.b[0]), x1))
                for s in e.segs
                if abs(s.a[1] - s.b[1]) < 1.0 and abs(s.a[1] - e.floor - top) <= 2.0
            ]
            if sum(b - a for a, b in _joined([c for c in spans if c[1] > c[0]])) >= 0.9 * (x1 - x0):
                found.add(round(top))
    return float(found.pop()) if len(found) == 1 else None


DROP_MAX = 300.0  # 내림천장으로 볼 가장 큰 내림


def ceiling_drop(elevs: list[Elevation], rid: str, zone: Polygon, base: float) -> float | None:
    """입면의 천장선 아래로 내려온 단 중 zone과 가로 위치·폭이 맞는 것의 아랫면 높이.

    단 = 양 끝에서 천장선까지 올라가는 짧은 세로선과 그 아래 끝을 잇는 가로선. 맞는 입면이 없거나 값이 다르면 None.
    """
    found: set[float] = set()
    for e in elevs:
        if e.room_id != rid or e.axis is None:
            continue
        ps = [_proj(q, e.axis) for q in zone.exterior.coords]
        x0, x1 = (e.box[0] + p - e.start for p in (min(ps), max(ps)))
        ends: list[set[float]] = [set(), set()]
        for s in e.segs:
            lo, hi = sorted((s.a[1] - e.floor, s.b[1] - e.floor))
            if abs(s.a[0] - s.b[0]) >= 1.0 or abs(hi - base) > 2.0 or not 10.0 <= base - lo <= DROP_MAX:
                continue
            for side, x in zip(ends, (x0, x1), strict=True):
                if abs(s.a[0] - x) <= POS_TOL:
                    side.add(round(lo, 1))
        for low in ends[0]:
            if not any(abs(low - t) <= 2.0 for t in ends[1]):
                continue
            spans = [
                (max(min(s.a[0], s.b[0]), x0), min(max(s.a[0], s.b[0]), x1))
                for s in e.segs
                if abs(s.a[1] - s.b[1]) < 1.0 and abs(s.a[1] - e.floor - low) <= 2.0
            ]
            if sum(b - a for a, b in _joined([c for c in spans if c[1] > c[0]])) >= 0.9 * (x1 - x0):
                found.add(round(low))
    return float(found.pop()) if len(found) == 1 else None


def _finish_notes(e: Elevation, rid: str, texts: list[tuple[Pt, str]]) -> list[dict[str, Any]]:
    """입면 마감 문자 (FR-15f): `~마감~`이 들어간 문자를 그 입면의 벽면 메모로."""
    out = []
    seen = set()
    for _, t in texts:
        label = t.replace("\n", " ").strip().strip("~").strip()
        if not label or not any(w in label for w in FINISH_WORDS) or label in seen:
            continue
        seen.add(label)
        note: dict[str, Any] = {"room_id": rid, "surface": "wall", "label": label, "source": "elevation_text"}
        if len(e.wall_ids) == 1:
            note["wall_id"] = e.wall_ids[0]
        out.append(note)
    return out


def room_ceiling(heights: list[float]) -> float:
    """실의 입면 높이 중 가장 많이 나온 값 (같으면 큰 값)."""
    c = Counter(round(h) for h in heights)
    return float(max(c.items(), key=lambda kv: (kv[1], kv[0]))[0])
