"""천장고 문자 (FR-15), 우물천장 (FR-15b), 조명과 조명 기호표 (FR-15e)."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union

from interior3d.common.warnings import Notices
from interior3d.plan_parser.layer_map import LayerMap
from interior3d.plan_parser.reader import SpaceData
from interior3d.plan_parser.sheets import Sheet

Pt = tuple[float, float]


def ceiling_value(text: str, layer_map: LayerMap) -> float | None:
    """`ch: 2440` → 2440, `천장 h240` → 2400 (3자리는 cm로 보고 ×10)."""
    for pat in layer_map.text_patterns.get("ceiling_height", []):
        m = pat.search(text)
        if m:
            v = float(m.group(1))
            return v * 10 if len(m.group(1)) == 3 else v
    return None


def _in_vp(p: Pt, vp: Any) -> bool:
    return abs(p[0] - vp.center[0]) <= vp.width / 2 and abs(p[1] - vp.center[1]) <= vp.height / 2


def ceiling_texts(
    model: SpaceData, sheets: list[Sheet], layer_map: LayerMap
) -> list[tuple[Pt | None, float, str]]:
    """천장고 문자 → (모형 좌표 또는 None(시트 전체), 값 mm, 원문). 입면 시트 문자는 입면 짝짓기에서."""
    out: list[tuple[Pt | None, float, str]] = []
    for t in model.texts:
        v = ceiling_value(t.text, layer_map)
        if v is not None:
            out.append((t.pos, v, t.text))
    for sh in sheets:
        if sh.kind in ("elevation", "survey", "structure"):
            continue
        for t in sh.texts:
            v = ceiling_value(t.text, layer_map)
            if v is None:
                continue
            vp = next((vp for vp in sh.viewports if _in_vp(t.pos, vp)), None)
            out.append((vp.to_model(t.pos) if vp else None, v, t.text))
    return out


def resolve_ceilings(
    found: list[tuple[Pt | None, float, str]],
    rooms: dict[str, Polygon],
    notices: Notices,
) -> tuple[dict[str, float], float | None]:
    """실 안 문자 → 그 실, 나머지 → 도면 기본 천장고 (가장 많이 나온 값, 여럿이면 PLAN-044)."""
    per_room: dict[str, list[float]] = {}
    general: list[float] = []
    for p, v, _ in found:
        rid = next((r for r, poly in rooms.items() if p is not None and poly.contains(Point(p))), None)
        if rid:
            per_room.setdefault(rid, []).append(v)
        else:
            general.append(v)
    result: dict[str, float] = {}
    for rid, vals in per_room.items():
        result[rid] = _mode(vals)
        if len(set(vals)) > 1:
            notices.add(
                "PLAN-044",
                "warn",
                f"실 {rid}의 천장고 문자 값이 여러 개입니다 ({', '.join(f'{v:.0f}' for v in sorted(set(vals)))}). "
                f"가장 많이 나온 {result[rid]:.0f}mm를 썼습니다.",
                rid,
            )
    default = None
    if general:
        default = _mode(general)
        if len(set(general)) > 1:
            notices.add(
                "PLAN-044",
                "warn",
                f"도면의 천장고 문자 값이 여러 개입니다 ({', '.join(f'{v:.0f}' for v in sorted(set(general)))}). "
                f"가장 많이 나온 {default:.0f}mm를 기본 천장고로 썼습니다.",
            )
    return result, default


def _mode(vals: list[float]) -> float:
    c = Counter(vals)
    return max(c.items(), key=lambda kv: (kv[1], kv[0]))[0]


# ---------------------------------------------------------------- 우물천장


def offset_value(text: str, layer_map: LayerMap) -> float | None:
    """`+150` → 150."""
    for pat in layer_map.text_patterns.get("ceiling_offset", []):
        m = pat.search(text.strip())
        if m:
            return float(m.group(1))
    return None


RECESS_MAX_W = 400.0  # 벽에 붙은 커튼박스·간접조명 자리의 최대 폭
RECESS_MIN_L = 600.0


def _wall_recesses(model: SpaceData, rooms: dict[str, Polygon]) -> list[tuple[str, Polygon, str]]:
    """닫히지 않은 `ceiling_marks` 선이 벽과 함께 막는 좁은 띠 (커튼박스, 벽 쪽 간접조명 자리)."""
    closed = {p.handle for p in model.polys if p.role == "ceiling_marks"}
    lines = [
        (_longer(s.a, s.b, 2.0), s.handle)
        for s in model.segments
        if s.role == "ceiling_marks" and not s.in_block and s.length > 1.0 and s.handle not in closed
    ]
    out = []
    for rid, room in rooms.items():
        near = room.buffer(5.0)
        mine = [(g, h) for g, h in lines if near.contains(g)]
        if not mine:
            continue
        for face in polygonize(unary_union([room.exterior, *(g for g, _ in mine)])):
            a, b = _sides(face)
            if b > RECESS_MAX_W or a < RECESS_MIN_L or face.intersection(room.exterior).length < 0.3 * a:
                continue
            handle = next((h for g, h in mine if g.buffer(1.0).intersection(face).length > 100), "")
            out.append((rid, face, handle))
    return out


def _longer(a: Pt, b: Pt, by: float) -> LineString:
    """양 끝을 by만큼 늘인 선 (벽면에 조금 못 미친 끝을 붙이기 위함)."""
    d = math.dist(a, b)
    ux, uy = (b[0] - a[0]) / d * by, (b[1] - a[1]) / d * by
    return LineString([(a[0] - ux, a[1] - uy), (b[0] + ux, b[1] + uy)])


def _sides(poly: Polygon) -> tuple[float, float]:
    """최소 외접 사각형의 (긴 변, 짧은 변)."""
    r = list(poly.minimum_rotated_rectangle.exterior.coords)
    a, b = math.dist(r[0], r[1]), math.dist(r[1], r[2])
    return max(a, b), min(a, b)


def _clashes(a: Polygon, b: Polygon) -> bool:
    """같은 영역이거나 일부만 겹치는가 (한쪽이 다른 쪽 안에 있으면 아님)."""
    common = a.intersection(b).area
    small, big = sorted((a.area, b.area))
    return common > 0.01 * small and (common < 0.99 * small or small > 0.95 * big)


def find_zones(
    model: SpaceData,
    rooms: dict[str, Polygon],
    layer_map: LayerMap,
    notices: Notices,
    step_of: Callable[[str, Polygon], float | None] = lambda _r, _z: None,
) -> list[tuple[str, Polygon, float, str]]:
    """`ceiling_marks` 닫힌 외곽 안에 `+숫자` 문자 → (실 id, 영역, 높이 차, 출처 plan|elevation).

    숫자가 없는 외곽과 벽에 붙은 띠는 `step_of`(입면도에서 읽은 높이 차, 내림이면 음수)가 있을 때만 쓰고,
    없으면 무시. 영역끼리는 안팎으로만 겹칠 수 있다.
    """
    texts = [(t, offset_value(t.text, layer_map)) for t in model.texts]
    texts = [(t, v) for t, v in texts if v is not None]
    out: list[tuple[str, Polygon, float, str]] = []

    def from_elevation(rid: str, g: Polygon, handle: str, what: str) -> None:
        dz = step_of(rid, g)
        if not dz or any(r == rid and _clashes(z, g) for r, z, *_ in out):
            return
        out.append((rid, orient(g, sign=1.0), dz, "elevation"))
        what = "내림천장" if dz < 0 else what
        notices.add(
            "PLAN-047",
            "info",
            f"{what}에 높이 문자가 없어 입면도에서 {dz:+,.0f}mm로 읽었습니다.",
            handle,
        )

    for p in model.polys:
        if p.role != "ceiling_marks" or p.hatch or len(p.points) < 3:
            continue
        g = Polygon(p.points).buffer(0)
        if g.is_empty or g.area < 100_000:
            continue
        inside = [v for t, v in texts if g.contains(Point(t.pos))]
        if not inside:
            rid = next((r for r, poly in rooms.items() if poly.buffer(1.0).contains(g)), None)
            if rid:
                from_elevation(rid, g, p.handle, "우물천장")
            continue
        hits = [(r, poly.intersection(g).area) for r, poly in rooms.items()]
        hits = [(r, a) for r, a in hits if a > 0.1 * g.area]
        if len(hits) != 1:
            notices.add(
                "PLAN-046",
                "warn",
                "우물천장 외곽이 실 하나에 들어 있지 않아 해석하지 못했습니다."
                if hits
                else "우물천장 외곽이 어느 실에도 들어 있지 않습니다.",
                p.handle,
            )
            continue
        rid = hits[0][0]
        zone = rooms[rid].intersection(g)
        if zone.geom_type != "Polygon":
            continue
        out.append((rid, orient(zone, sign=1.0), max(inside), "plan"))
    for rid, face, handle in _wall_recesses(model, rooms):
        from_elevation(rid, face, handle, "벽 쪽 천장 홈(커튼박스)")
    return out


def zone_offset(rid: str | None, p: Pt, zones: list[tuple[str, Polygon, float]]) -> float | None:
    """점이 들어 있는 가장 작은 천장 영역의 높이 차 (영역 밖이면 None)."""
    hits = [(z.area, dz) for r, z, dz in zones if r == rid and z.contains(Point(p))]
    return min(hits)[1] if hits else None


# ---------------------------------------------------------------- 조명


@dataclass
class ScheduleRow:
    code: str
    shape: str  # round | square | long
    size: float
    label: str
    color_temp_k: int | None
    watt: float | None


def _shape_of(w: float, h: float, round_: bool) -> str:
    if round_:
        return "round"
    a, b = max(w, h), min(w, h)
    return "long" if b > 0 and a / b > 2.5 else "square"


def read_schedule(layouts: list[SpaceData]) -> list[ScheduleRow]:
    """배치 공간 `lighting_schedule` 표: 행마다 L번호, 기호(원·사각), 이름, 색온도(K), 와트(W)."""
    rows: list[ScheduleRow] = []
    for sp in layouts:
        texts = [t for t in sp.texts if t.role == "lighting_schedule"]
        codes = [t for t in texts if re.fullmatch(r"L\d{1,2}", t.text.strip())]
        if not codes:
            continue
        ys = sorted(t.pos[1] for t in codes)
        pitch = min((b - a for a, b in zip(ys, ys[1:], strict=False) if b - a > 1), default=1000.0)
        band = pitch * 0.45
        circles = [c for c in sp.circles if c.role == "lighting_schedule"]
        polys = [p for p in sp.polys if p.role == "lighting_schedule" and not p.hatch]
        for c in codes:
            y = c.pos[1] + c.height / 2
            row_texts = [t for t in texts if abs(t.pos[1] + t.height / 2 - y) <= band and t is not c]
            shape, size = "", 0.0
            for ci in circles:
                if abs(ci.center[1] - y) <= band:
                    shape, size = "round", ci.radius * 2
                    break
            if not shape:
                for p in polys:
                    ys_ = [q[1] for q in p.points]
                    xs_ = [q[0] for q in p.points]
                    if abs((min(ys_) + max(ys_)) / 2 - y) <= band:
                        w, h = max(xs_) - min(xs_), max(ys_) - min(ys_)
                        shape, size = _shape_of(w, h, False), max(w, h)
                        break
            k = w_ = None
            label = ""
            for t in sorted(row_texts, key=lambda t: t.pos[0]):
                s = t.text.strip()
                mk = re.fullmatch(r"(\d{4})\s*K", s, re.I)
                mw = re.fullmatch(r"(\d+(?:\.\d+)?)\s*W", s, re.I)
                if mk:
                    k = int(mk.group(1))
                elif mw:
                    w_ = float(mw.group(1))
                elif len(s) > len(label) and not re.fullmatch(r"[\d\s.,:×xX*()\-]+", s):
                    label = s
            rows.append(ScheduleRow(c.text.strip(), shape, size, label, k, w_))
    return rows


BAR_W = (15.0, 60.0)
BAR_MIN_L = 300.0


def _light_bars(model: SpaceData) -> list[tuple[Pt, float, float, str]]:
    """조명 레이어에 블록 없이 그린 가는 닫힌 사각형 → (중심, X 크기, Y 크기, 핸들). 축에 나란한 것만."""
    groups: dict[str, list[Any]] = {}
    for s in model.segments:
        if s.role == "lighting" and not s.in_block:
            groups.setdefault(s.handle, []).append(s)
    out = []
    for handle, segs in groups.items():
        pts = {(round(q[0], 1), round(q[1], 1)) for s in segs for q in (s.a, s.b)}
        xs, ys = {x for x, _ in pts}, {y for _, y in pts}
        if len(segs) != 4 or len(pts) != 4 or len(xs) != 2 or len(ys) != 2:
            continue
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if BAR_W[0] <= min(w, h) <= BAR_W[1] and max(w, h) >= BAR_MIN_L:
            out.append((((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2), w, h, handle))
    return out


def find_lights(
    model: SpaceData,
    rooms: dict[str, Polygon],
    ceilings: dict[str, float],
    zones: list[tuple[str, Polygon, float]],
    schedule: list[ScheduleRow],
    pp: dict[str, Any],
    default_ceiling: float,
    notices: Notices,
) -> list[dict[str, Any]]:
    """조명 블록(또는 조명 레이어 원) → lights 항목 (id는 부르는 쪽에서)."""
    table = pp.get("light_kind_by_size", [])
    temps = [r.color_temp_k for r in schedule if r.color_temp_k]
    fallback_k = int(_mode(temps)) if temps else int(pp.get("default_color_temp_k", 3000))
    found: list[tuple[Pt, float, float, bool, str]] = []
    for ins in model.inserts:
        if ins.role != "lighting" or ins.in_block or not ins.outline:
            continue
        r = ins.outline
        w, h = math.dist(r[0], r[1]), math.dist(r[1], r[2])
        c = (sum(p[0] for p in r) / 4, sum(p[1] for p in r) / 4)
        found.append((c, w, h, ins.shape == "round", ins.handle))
    for ci in model.circles:
        if ci.role == "lighting" and not ci.in_block:
            found.append((ci.center, ci.radius * 2, ci.radius * 2, True, ci.handle))
    # 바 조명: 천장 턱·커튼박스 영역 안에 낱선으로 그린 가는 사각형. 다른 곳의 것은 높이를 몰라 읽지 않는다
    for c, w, h, handle in _light_bars(model):
        rid = next((r for r, poly in rooms.items() if poly.contains(Point(c))), None)
        if rid and zone_offset(rid, c, zones) is not None:
            found.append((c, w, h, False, handle))
    out = []
    unmatched = 0
    for c, w, h, round_, _handle in found:
        shape = _shape_of(w, h, round_)
        size = max(w, h)
        kind = "other"
        for max_w, tshape, tkind in table:
            if (tshape == shape or (tshape == "square" and shape == "square")) and size <= max_w:
                kind = tkind
                break
        rid = next((r for r, poly in rooms.items() if poly.contains(Point(c))), None)
        z = ceilings.get(rid, default_ceiling) if rid else default_ceiling
        if rid and (dz := zone_offset(rid, c, zones)) is not None:
            z = ceilings.get(rid, default_ceiling) + dz
        item: dict[str, Any] = {
            "kind": kind,
            "position": [round(c[0], 1) + 0.0, round(c[1], 1) + 0.0, round(z, 1)],
            "size_mm": [round(max(w, 1.0), 1), round(max(h, 1.0), 1)],
        }
        if rid:
            item["room_id"] = rid
        same = [r for r in schedule if r.shape == shape]
        if same:
            row = min(same, key=lambda r: abs(r.size - size))
            item["schedule_code"] = row.code
            if row.label:
                item["label"] = row.label
            item["color_temp_k"] = row.color_temp_k or fallback_k
            if row.watt:
                item["watt"] = row.watt
        else:
            item["color_temp_k"] = fallback_k
            unmatched += 1
        out.append(item)
    if unmatched:
        notices.add(
            "PLAN-075",
            "info",
            f"조명 {unmatched}개를 조명 기호표와 대응하지 못해 색온도 {fallback_k}K를 썼습니다.",
        )
    return out
