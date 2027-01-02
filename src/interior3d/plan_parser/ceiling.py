"""천장고 문자 (FR-15), 우물천장 (FR-15b), 조명과 조명 기호표 (FR-15e)."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from shapely.geometry import Point, Polygon
from shapely.geometry.polygon import orient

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


def find_zones(
    model: SpaceData,
    rooms: dict[str, Polygon],
    layer_map: LayerMap,
    notices: Notices,
    step_of: Callable[[str, Polygon], float | None] = lambda _r, _z: None,
) -> list[tuple[str, Polygon, float, str]]:
    """`ceiling_marks` 닫힌 외곽 안에 `+숫자` 문자 → (실 id, 영역, 높이 차, 출처 plan|elevation).

    숫자가 없는 외곽은 `step_of`(입면도에서 읽은 높이 차)가 있을 때만 쓰고, 없으면 무시.
    """
    texts = [(t, offset_value(t.text, layer_map)) for t in model.texts]
    texts = [(t, v) for t, v in texts if v is not None]
    out = []
    for p in model.polys:
        if p.role != "ceiling_marks" or p.hatch or len(p.points) < 3:
            continue
        g = Polygon(p.points).buffer(0)
        if g.is_empty or g.area < 100_000:
            continue
        inside = [v for t, v in texts if g.contains(Point(t.pos))]
        if not inside:
            rid = next((r for r, poly in rooms.items() if poly.buffer(1.0).contains(g)), None)
            dz = step_of(rid, g) if rid else None
            if rid and dz and not any(r == rid and z.intersects(g) for r, z, *_ in out):
                out.append((rid, orient(g, sign=1.0), dz, "elevation"))
                notices.add(
                    "PLAN-047",
                    "info",
                    f"우물천장 외곽에 높이 문자가 없어 입면도에서 +{dz:,.0f}mm로 읽었습니다.",
                    p.handle,
                )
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
    return out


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
        for zr, zp, dz in zones:
            if zr == rid and zp.contains(Point(c)):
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
