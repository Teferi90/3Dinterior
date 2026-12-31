"""마감 메모: 바닥 무늬 (FR-15c), 도배마감 시트 (FR-15d).

메모는 마감 자체가 아니라 ⑦에서 사람이 라이브러리 마감재를 고를 때 참고하는 도면 문자·무늬다.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import unary_union

from interior3d.common.warnings import Notices
from interior3d.plan_parser.linework import Frame, dominant_angle, turn
from interior3d.plan_parser.reader import PolyRec, Seg, SpaceData
from interior3d.plan_parser.sheets import Sheet

Pt = tuple[float, float]
LEGEND_BELOW = 400.0  # 범례 견본 아래 문자
LEGEND_SAMPLE = 2500.0  # 범례 견본의 최대 길이
LEGEND_REACH = 1500.0  # 범례 견본 오른쪽 문자 (FR-15d)
WALL_REACH = 300.0  # 색 선 ↔ 벽면
MIN_TILE, MAX_TILE = 50.0, 2000.0


# ---------------------------------------------------------------- 바닥 무늬


def _families(segs: list[Seg]) -> list[tuple[float, list[float], list[Seg]]]:
    """평행선 묶음: (각도, 법선 거리 목록, 선분)."""
    fams: list[tuple[float, list[float], list[Seg]]] = []
    for s in segs:
        if s.length < 1:
            continue
        th = math.degrees(math.atan2(s.b[1] - s.a[1], s.b[0] - s.a[0])) % 180.0
        a = math.radians(th)
        off = -s.a[0] * math.sin(a) + s.a[1] * math.cos(a)
        for f in fams:
            d = abs(f[0] - th) % 180
            if min(d, 180 - d) <= 0.5:
                f[1].append(off)
                f[2].append(s)
                break
        else:
            fams.append((th, [off], [s]))
    return fams


def _spacing(offsets: list[float]) -> float | None:
    vals = sorted(set(round(o, 1) for o in offsets))
    diffs = [round(b - a) for a, b in zip(vals, vals[1:], strict=False) if MIN_TILE <= b - a <= MAX_TILE]
    if not diffs:
        return None
    return float(Counter(diffs).most_common(1)[0][0])


def floor_notes(
    model: SpaceData,
    rooms: dict[str, Polygon],
    cover_ratio: float,
    notices: Notices,
    room_names: dict[str, str],
) -> dict[str, dict[str, Any]]:
    """`floor_pattern` 줄눈 선(또는 무늬 해치) → 실별 바닥 메모. 무늬 없는 실은 PLAN-070 정보."""
    segs = [s for s in model.segments if s.role == "floor_pattern"]
    hatches = [p for p in model.polys if p.role == "floor_pattern" and p.hatch and not p.solid]
    out: dict[str, dict[str, Any]] = {}
    for rid, room in rooms.items():
        area = room.area
        inner = [s for s in segs if room.buffer(10).intersects(LineString([s.a, s.b]))]
        covered = Polygon()
        tile: list[float] = []
        if inner:
            fams = [f for f in _families(inner) if len(f[2]) >= 3]
            fills = []
            for _th, offs, fs in fams:
                sp = _spacing(offs)
                if sp is None:
                    continue
                tile.append(sp)
                fills.append(
                    unary_union([LineString([s.a, s.b]).buffer(sp / 2 + 1, cap_style="flat") for s in fs])
                )
            if len(fills) >= 2:
                covered = fills[0]
                for f in fills[1:]:
                    covered = covered.intersection(f)
            elif fills:
                covered = fills[0]
        hatch_tiles: list[float] = []
        for h in hatches:
            g = Polygon(h.points).buffer(0)
            if g.intersects(room):
                covered = unary_union([covered, g])
                hatch_tiles = [off for _, off in h.pattern] or hatch_tiles
        ratio = covered.intersection(room).area / area if area else 0.0
        if not tile and hatch_tiles:
            tile = sorted(hatch_tiles)[:2]
        if ratio <= 0.02:
            notices.add(
                "PLAN-070",
                "info",
                f"{room_names.get(rid, rid)}: 바닥 무늬(tile)가 없어 기본 바닥재를 썼습니다.",
                rid,
            )
            continue
        note: dict[str, Any] = {
            "surface": "floor",
            "label": "타일" if ratio > cover_ratio else "부분 타일",
            "source": "floor_pattern",
        }
        if len(tile) >= 2:
            note["tile_mm"] = sorted(tile)[:2]
        elif len(tile) == 1:
            note["tile_mm"] = [tile[0], tile[0]]
        out[rid] = note
    return out


# ---------------------------------------------------------------- 도배마감 시트


def _in_any_vp(p: Pt, sheet: Sheet) -> Any:
    for vp in sheet.viewports:
        if abs(p[0] - vp.center[0]) <= vp.width / 2 and abs(p[1] - vp.center[1]) <= vp.height / 2:
            return vp
    return None


def _legend(sheet: Sheet, segs: list[Seg], fills: list[PolyRec]) -> dict[str, str]:
    """범례: 뷰포트 밖의 짧은 색 견본 + 오른쪽 1,500mm 이내 문자 → {색: 제품 문자}."""
    table: dict[str, str] = {}
    samples: list[tuple[str, float, float, float, float]] = []  # (색, 왼쪽·오른쪽 끝 x, 가운데 y, 높이)
    for s in segs:
        mid = ((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2)
        if s.color and _in_any_vp(mid, sheet) is None and s.length <= LEGEND_SAMPLE:
            samples.append((s.color, min(s.a[0], s.b[0]), max(s.a[0], s.b[0]), mid[1], 0.0))
    for f in fills:
        xs, ys = [q[0] for q in f.points], [q[1] for q in f.points]
        c = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        if f.color and _in_any_vp(c, sheet) is None and max(xs) - min(xs) <= LEGEND_SAMPLE:
            samples.append((f.color, min(xs), max(xs), c[1], max(ys) - min(ys)))
    for color, x_start, x_end, y, h in samples:
        best = None
        for t in sheet.texts:
            dx = t.pos[0] - x_end
            dy = abs(t.pos[1] + t.height / 2 - y)
            if 0 <= dx <= LEGEND_REACH and dy <= max(400.0, h / 2):
                if best is None or dx < best[0]:
                    best = (dx, t.text.replace("\n", " ").strip())
        if best is None:
            # 견본 바로 아래에 왼쪽을 맞춰 적은 문자 (실제 도면 2: 견본이 문자보다 100~310mm 위)
            under = [
                (y - t.pos[1], t.text.replace("\n", " ").strip())
                for t in sheet.texts
                if x_start - 100 <= t.pos[0] <= x_end and 0 < y - t.pos[1] <= LEGEND_BELOW
            ]
            best = min(under, default=None)
        if best and color not in table:
            table[color] = re.sub(r"\s+", " ", best[1].lstrip("*")).strip()
    return table


def wallpaper_notes(
    sheets: list[Sheet],
    layouts: dict[str, SpaceData],
    rooms: dict[str, Polygon],
    walls: dict[str, Polygon],
    fill_layers: set[str],
    notices: Notices,
    ceiling_segs: list[Seg] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """도배마감 시트의 색 선·색 채움 → 실별 벽면 메모 (FR-15d)."""
    from interior3d.plan_parser.layer_map import norm_layer

    out: dict[str, list[dict[str, Any]]] = {}
    for sh in sheets:
        if sh.kind != "wallpaper" or not sh.viewports:
            continue
        sp = layouts[sh.layout]
        segs = [
            s for s in sp.segments if s.role == "wallpaper_marks" and sh.contains(s.a) and sh.contains(s.b)
        ]
        fills = [
            p for p in sp.polys if p.hatch and norm_layer(p.layer) in fill_layers and sh.contains(p.points[0])
        ]
        legend = _legend(sh, segs, fills)
        # 색 채움의 테두리로 그린 사각형은 벽면 선이 아님
        fill_edges = [Polygon(f.points).buffer(0).exterior.buffer(20.0) for f in fills if len(f.points) >= 3]
        line_walls: dict[str, set[str]] = {}
        for s in segs:
            mid = ((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2)
            vp = _in_any_vp(mid, sh)
            if vp is None:
                continue  # 범례
            if any(e.contains(LineString([s.a, s.b])) for e in fill_edges):
                continue
            label = legend.get(s.color or "")
            if label is None:
                notices.add(
                    "PLAN-072",
                    "warn",
                    f"도배마감 시트의 색 선(색 {s.color or '없음'})을 범례에서 찾지 못했습니다.",
                    s.handle,
                )
                continue
            a, b = vp.to_model(s.a), vp.to_model(s.b)
            hit = _wall_face(a, b, rooms, walls)
            if hit is None:
                notices.add(
                    "PLAN-073",
                    "warn",
                    f"도배마감 시트의 색 선({label})에 맞는 벽면을 찾지 못했습니다.",
                    s.handle,
                )
                continue
            rid, wid = hit
            line_walls.setdefault(rid, set()).add(wid)
            _add(
                out,
                rid,
                {
                    "surface": "wall",
                    "wall_id": wid,
                    "label": label,
                    "color_hex": s.color,
                    "source": "wallpaper_sheet",
                },
            )
        for f in fills:
            xs, ys = [q[0] for q in f.points], [q[1] for q in f.points]
            c = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
            vp = _in_any_vp(c, sh)
            if vp is None:
                continue
            label = legend.get(f.color or "")
            if label is None:
                notices.add(
                    "PLAN-072",
                    "warn",
                    f"도배마감 시트의 색 채움(색 {f.color or '없음'})을 범례에서 찾지 못했습니다.",
                    f.handle,
                )
                continue
            mc = Point(vp.to_model(c))
            rid = next((r for r, poly in rooms.items() if poly.contains(mc)), None)
            if rid is None:
                continue
            partial = _on_ceiling_shape([vp.to_model(q) for q in f.points], ceiling_segs or [])
            if partial:
                notices.add(
                    "PLAN-074",
                    "info",
                    f"도배마감 시트의 색 채움({label})이 천장 모양 선과 같은 자리여서 천장 일부 영역의 마감으로 읽었습니다. "
                    "벽 마감이면 운영 화면에서 바꾸세요.",
                    f.handle,
                )
                label += " (일부 영역)"
            surface = "ceiling" if partial or "천장" in label else "wall"
            if surface == "ceiling":
                _add(
                    out,
                    rid,
                    {"surface": "ceiling", "label": label, "color_hex": f.color, "source": "wallpaper_sheet"},
                )
                continue
            for wid in room_walls(rooms[rid], walls):
                if wid in line_walls.get(rid, set()):
                    continue
                _add(
                    out,
                    rid,
                    {
                        "surface": "wall",
                        "wall_id": wid,
                        "label": label,
                        "color_hex": f.color,
                        "source": "wallpaper_sheet",
                    },
                )
    return out


def _on_ceiling_shape(points: list[Pt], segs: list[Seg]) -> bool:
    """색 채움이 천장 모양 선(우물천장·간접조명 외곽)과 세 변 넘게 겹치는가 (실제 도면 2 거실)."""
    if len(points) != 4 or not segs:
        return False
    lines = [(s.a, s.b) for s in segs if s.length > 0]
    ring = [(points[k], points[(k + 1) % 4]) for k in range(4)]
    ang = dominant_angle(ring)
    xs, ys = zip(*(turn(q, -ang) for q in points), strict=True)
    cover = Frame(lines, ang).coverage((min(xs), min(ys), max(xs), max(ys)))
    return sum(c >= 0.8 for c in cover) >= 3


def _add(out: dict[str, list[dict[str, Any]]], rid: str, note: dict[str, Any]) -> None:
    note = {k: v for k, v in note.items() if v is not None}
    lst = out.setdefault(rid, [])
    if note not in lst:
        lst.append(note)


def room_walls(room: Polygon, walls: dict[str, Polygon], min_len: float = 100.0) -> list[str]:
    """실 외곽에 100mm 넘게 닿는 벽."""
    ring = room.exterior
    return sorted(wid for wid, w in walls.items() if w.buffer(1.0).intersection(ring).length > min_len)


def _wall_face(a: Pt, b: Pt, rooms: dict[str, Polygon], walls: dict[str, Polygon]) -> tuple[str, str] | None:
    """색 선(모형 좌표)과 300mm 이내로 평행한 실 외곽 변 → (실, 벽)."""
    line = LineString([a, b])
    th = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0
    mid = line.interpolate(0.5, normalized=True)
    best = None
    for rid, room in rooms.items():
        geoms = [room] if isinstance(room, Polygon) else list(MultiPolygon(room).geoms)
        for g in geoms:
            pts = list(g.exterior.coords)
            for p, q in zip(pts, pts[1:], strict=False):
                eth = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) % 180.0
                d = abs(eth - th) % 180
                if min(d, 180 - d) > 2.0:
                    continue
                edge = LineString([p, q])
                dist = edge.distance(mid)
                if dist > WALL_REACH:
                    continue
                if not room.buffer(WALL_REACH).contains(mid):
                    continue
                if best is None or dist < best[0]:
                    best = (dist, rid, edge)
    if best is None:
        return None
    _, rid, edge = best
    cands = [(w.buffer(1.0).intersection(edge).length, wid) for wid, w in walls.items()]
    cands = [(ln, wid) for ln, wid in cands if ln > 0]
    if not cands:
        return None
    # 색 선 가운데와 가장 가까운 벽
    wid = min(cands, key=lambda c: walls[c[1]].distance(mid))[1]
    return rid, wid
