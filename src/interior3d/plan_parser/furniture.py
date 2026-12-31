"""붙박이 (FR-13a), 이동 가구·위생도기 (FR-13), 에어컨 (FR-14).

- 붙박이: `builtin`(FUR) 닫힌 외곽 안에 대각선 한 줄 / X, 또는 숨은선 외곽. 기호 없는 외곽은 이동 가구로 넘김
- 가구: 블록은 블록 외곽 1개 = 1개, 블록이 아닌 선은 50mm 이내끼리 묶어 최소 외접 사각형
- 이름·치수 문자: 가구 외곽 600mm 이내 `label_text` 문자 중 가장 가까운 가구에 붙임
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from shapely.geometry import LineString, MultiPoint, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.strtree import STRtree

from interior3d.common.warnings import Notices
from interior3d.plan_parser.layer_map import LayerMap
from interior3d.plan_parser.reader import InsertRec, PolyRec, Seg, SpaceData, TextRec

Pt = tuple[float, float]
TEXT_REACH = 600.0  # 가구 외곽에서 문자까지 (FR-13)
GROUP_GAP = 50.0  # 블록이 아닌 가구 선 묶음
MIN_FURNITURE_AREA = 50_000.0  # 0.05㎡
CORNER_TOL = 50.0  # 대각선 끝점과 외곽 꼭짓점
SIZE_TOL = 0.10  # 치수 문자 vs 외곽 (PLAN-053)
AIRCON_TOL = 60.0
FURNITURE_ROLES = ("furniture", "sanitary", "builtin")
#: 블록 이름이 제품명처럼 보이는가 (영문·숫자, 자동 이름 제외)
PRODUCT_BLOCK = re.compile(r"^(?![A*]\$|\*U|\*D|_)[A-Za-z0-9][A-Za-z0-9\-_. ]{1,30}$")
#: 붙박이 종류 문자 (FR-13a). 레이어 대응표 [builtin_labels]가 있으면 그것을 씀
DEFAULT_BUILTIN_LABELS = {
    "하부장": "base_cabinet",
    "상부장": "wall_cabinet",
    "키큰장": "tall_cabinet",
    "신발장": "tall_cabinet",
    "냉장고장": "tall_cabinet",
    "붙박이장": "wardrobe",
    "아일랜드": "island",
    "선반": "shelf",
}


def is_hidden(linetype: str) -> bool:
    """숨은선 계열 선 종류인가."""
    lt = linetype.upper()
    return "HIDDEN" in lt or "DASH" in lt


@dataclass
class Item:
    """가구 후보 (블록 또는 선 묶음)."""

    rect: list[Pt]
    rotation: float  # W 방향 (도)
    width: float
    depth: float
    role: str
    layer: str
    handle: str
    block_name: str | None = None
    texts: list[TextRec] = field(default_factory=list)

    @property
    def center(self) -> Pt:
        xs, ys = [p[0] for p in self.rect], [p[1] for p in self.rect]
        return (sum(xs) / 4, sum(ys) / 4)

    @property
    def poly(self) -> Polygon:
        return Polygon(self.rect)


def _rect_dims(rect: list[Pt], prefer_angle: float | None = None) -> tuple[float, float, float]:
    """사각형 → (W 방향 각도, W, D). prefer_angle이 있으면 그 방향에 가까운 변이 W, 없으면 긴 변."""
    e1 = (rect[1][0] - rect[0][0], rect[1][1] - rect[0][1])
    e2 = (rect[2][0] - rect[1][0], rect[2][1] - rect[1][1])
    l1, l2 = math.hypot(*e1), math.hypot(*e2)
    a1 = math.degrees(math.atan2(e1[1], e1[0]))
    a2 = math.degrees(math.atan2(e2[1], e2[0]))
    if prefer_angle is not None:
        d1 = abs((a1 - prefer_angle + 90) % 180 - 90)
        d2 = abs((a2 - prefer_angle + 90) % 180 - 90)
        return (prefer_angle, l1, l2) if d1 <= d2 else (prefer_angle, l2, l1)
    ang, w, d = (a1, l1, l2) if l1 >= l2 - 0.01 else (a2, l2, l1)
    ang = (ang + 90) % 180 - 90  # (-90, 90]
    if ang <= -90 + 1e-6:
        ang += 180
    return ang, w, d


def _norm_rot(a: float) -> float:
    """(-180, 180]."""
    a = (a + 180.0) % 360.0 - 180.0
    if a <= -180.0 + 1e-9:
        a += 360.0
    return round(a + 0.0, 3)


# ---------------------------------------------------------------- 붙박이


@dataclass
class BuiltinFound:
    outline: Polygon
    symbol: str
    kind: str
    label: str
    handles: set[str]
    texts: list[TextRec] = field(default_factory=list)


def _diagonals(poly: PolyRec, segs: list[Seg]) -> int:
    pts = poly.points
    if len(pts) != 4:
        g = Polygon(pts).minimum_rotated_rectangle
        pts = list(g.exterior.coords)[:-1]
    found = 0
    for s in segs:
        if s.handle == poly.handle:
            continue
        ia = [i for i, p in enumerate(pts) if math.dist(p, s.a) <= CORNER_TOL]
        ib = [i for i, p in enumerate(pts) if math.dist(p, s.b) <= CORNER_TOL]
        if any((i - j) % 4 == 2 for i in ia for j in ib):
            found += 1
    return min(found, 2)


def find_builtins(
    space: SpaceData, texts: list[TextRec], layer_map: LayerMap, notices: Notices
) -> tuple[list[BuiltinFound], set[str], set[int]]:
    """FUR 닫힌 외곽 중 기호(대각선·X·숨은선)가 있는 것 = 붙박이. (붙박이, 쓴 핸들, 쓴 문자 번호)."""
    labels: dict[str, str] = layer_map.data.get("builtin_labels", DEFAULT_BUILTIN_LABELS)
    segs = [s for s in space.segments if s.role == "builtin" and not s.in_block]
    seg_tree = STRtree([LineString([s.a, s.b]) for s in segs]) if segs else None
    out: list[BuiltinFound] = []
    used: set[str] = set()
    used_texts: set[int] = set()
    for p in space.polys:
        if p.role != "builtin" or p.in_block or p.hatch or len(p.points) < 4:
            continue
        g = Polygon(p.points).buffer(0)
        if g.is_empty or g.area < MIN_FURNITURE_AREA:
            continue
        if is_hidden(p.linetype):
            symbol = "hidden_outline"
        else:
            near = [segs[int(i)] for i in seg_tree.query(g.buffer(CORNER_TOL))] if seg_tree else []
            n = _diagonals(p, near)
            symbol = {1: "single_diagonal", 2: "cross"}.get(n, "none")
        if symbol == "none":
            continue
        kind = layer_map.builtin_symbols.get(symbol)
        label = ""
        best = None
        for i, t in enumerate(texts):
            d = g.distance(Point(t.pos))
            if d > TEXT_REACH:
                continue
            for word, k in labels.items():
                if word in t.text and (best is None or d < best[0]):
                    best = (d, i, word, k)
        if best is not None:
            _, i, label, kind = best
            used_texts.add(i)
        if kind is None:
            kind = "wardrobe"
            notices.add(
                "PLAN-060", "warn", "붙박이의 종류를 정하지 못해 붙박이장으로 처리했습니다.", p.handle
            )
        diag_handles = {s.handle for s in segs if g.buffer(CORNER_TOL).contains(LineString([s.a, s.b]))}
        hs = {p.handle} | diag_handles
        used |= hs
        out.append(BuiltinFound(orient(g, sign=1.0), symbol, kind, label or _KIND_KO[kind], hs))
    return out, used, used_texts


_KIND_KO = {
    "base_cabinet": "하부장",
    "wall_cabinet": "상부장",
    "tall_cabinet": "키큰장",
    "wardrobe": "붙박이장",
    "island": "아일랜드",
    "shelf": "선반",
}


# ---------------------------------------------------------------- 이동 가구


def _block_items(space: SpaceData, roles: tuple[str, ...]) -> list[Item]:
    out = []
    for ins in space.inserts:
        if ins.role not in roles or ins.in_block or not ins.outline:
            continue
        ang, w, d = _rect_dims(ins.outline, prefer_angle=ins.rotation)
        out.append(
            Item(ins.outline, _norm_rot(ins.rotation), w, d, ins.role or "", ins.layer, ins.handle, ins.name)
        )
    return out


def _loose_items(space: SpaceData, roles: tuple[str, ...], skip: set[str]) -> list[Item]:
    geoms, recs = [], []
    for s in space.segments:
        if s.role in roles and not s.in_block and s.handle not in skip and s.length > 0:
            geoms.append(LineString([s.a, s.b]))
            recs.append((s.role, s.layer, s.handle))
    for a in space.arcs:
        if a.role in roles and not a.in_block and a.handle not in skip:
            pts = [a.point(a.start_angle + a.span * k / 8) for k in range(9)]
            geoms.append(LineString(pts))
            recs.append((a.role, a.layer, a.handle))
    for c in space.circles:
        if c.role in roles and not c.in_block and c.handle not in skip:
            geoms.append(Point(c.center).buffer(c.radius, quad_segs=4).exterior)
            recs.append((c.role, c.layer, c.handle))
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
        for j in tree.query(g.buffer(GROUP_GAP)):
            j = int(j)
            if j != i and g.distance(geoms[j]) <= GROUP_GAP:
                a, b = find(i), find(j)
                if a != b:
                    parent[a] = b
    groups: dict[int, list[int]] = {}
    for i in range(len(geoms)):
        groups.setdefault(find(i), []).append(i)
    out = []
    for idx in groups.values():
        pts = [c for i in idx for c in geoms[i].coords]
        mrr = MultiPoint(pts).minimum_rotated_rectangle
        if mrr.geom_type != "Polygon" or mrr.area < MIN_FURNITURE_AREA:
            continue
        rect = [(float(x), float(y)) for x, y in list(mrr.exterior.coords)[:-1]]
        ang, w, d = _rect_dims(rect)
        role, layer, handle = recs[min(idx, key=lambda i: recs[i][2])]
        out.append(Item(rect, _norm_rot(ang), w, d, role or "", layer, handle))
    return out


def _parse_dims(text: str, layer_map: LayerMap) -> tuple[dict[str, float] | None, str]:
    """치수 문자 → ({w, d, h}, 남은 이름 문자). 문자 붙은 치수가 먼저."""
    t = text.replace("\n", " ")
    for pat in layer_map.text_patterns.get("furniture_dims_lettered", []):
        found = {k.lower(): float(v) for k, v in pat.findall(t)}
        if "w" in found and "d" in found:
            rest = pat.sub(" ", t)
            return found, _clean_name(re.sub(r"\*", " ", rest))
    for pat in layer_map.text_patterns.get("furniture_dims", []):
        m = pat.search(t)
        if m:
            vals = [float(x) for x in m.groups() if x]
            dims = {"w": vals[0], "d": vals[1]}
            if len(vals) > 2:
                dims["h"] = vals[2]
            return dims, _clean_name(t[: m.start()] + " " + t[m.end() :])
    return None, _clean_name(t)


def _clean_name(t: str) -> str:
    t = re.sub(r"[*~]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t or re.fullmatch(r"[\d\s.,+\-*/×xX:]+", t) or len(t) > 20:
        return ""
    return t


def find_furniture(
    space: SpaceData,
    texts: list[TextRec],
    used_texts: set[int],
    skip_handles: set[str],
    layer_map: LayerMap,
    settings_pp: dict[str, Any],
    default_h: float,
    frozen_on_plan: set[str],
    notices: Notices,
) -> list[dict[str, Any]]:
    """이동 가구·위생도기·에어컨 → 장면 명세 furniture 항목 (id·room_id는 부르는 쪽에서)."""
    items = _block_items(space, FURNITURE_ROLES) + _loose_items(space, FURNITURE_ROLES, skip_handles)
    # 문자 → 가장 가까운 가구 (600mm 이내)
    if items:
        polys = [it.poly for it in items]
        tree = STRtree(polys)
        for i, t in enumerate(texts):
            if i in used_texts:
                continue
            p = Point(t.pos)
            best = None
            for j in tree.query(p.buffer(TEXT_REACH)):
                d = polys[int(j)].distance(p)
                if d <= TEXT_REACH and (best is None or d < best[0]):
                    best = (d, int(j))
            if best is not None:
                items[best[1]].texts.append(t)
    out: list[dict[str, Any]] = []
    for it in items:
        texts_sorted = sorted(it.texts, key=lambda t: it.poly.distance(Point(t.pos)))
        dims, name = None, ""
        for t in texts_sorted:
            d, n = _parse_dims(t.text, layer_map)
            if dims is None and d is not None:
                dims = d
                name = name or n
            elif not name and n:
                name = n
        if not name and it.block_name and PRODUCT_BLOCK.match(it.block_name):
            name = it.block_name
        w, d, h = it.width, it.depth, default_h
        source = "default"
        if dims is not None:
            dw, dd = dims["w"], dims["d"]
            pair_ok = (abs(dw - w) <= SIZE_TOL * w and abs(dd - d) <= SIZE_TOL * d) or (
                abs(dw - d) <= SIZE_TOL * d and abs(dd - w) <= SIZE_TOL * w
            )
            if pair_ok:
                w, d = (dw, dd) if abs(dw - w) <= SIZE_TOL * w else (dd, dw)
            else:
                notices.add(
                    "PLAN-053",
                    "info",
                    f"가구 치수 문자({dw:.0f}*{dd:.0f})가 도면 외곽 크기({w:.0f}×{d:.0f})와 10% 넘게 달라 외곽 크기를 썼습니다.",
                    it.handle,
                )
            if "h" in dims:
                h = dims["h"]
                source = "plan"
        item: dict[str, Any] = {
            "position": [round(it.center[0], 1) + 0.0, round(it.center[1], 1) + 0.0, 0],
            "rotation": it.rotation,
            "size": [round(w, 1), round(d, 1), round(h, 1)],
            "size_source": source,
            "_rect": it.rect,
        }
        if name:
            item["label"] = name
        else:
            notices.add(
                "PLAN-052",
                "warn",
                f"가구({it.layer} 레이어, {w:.0f}×{d:.0f}mm)에 이름·치수 문자가 없어 외곽 크기의 회색 상자로 둡니다.",
                it.handle,
            )
        out.append(item)
    out.extend(_aircon(space, settings_pp, default_h, frozen_on_plan, layer_map))
    return out


def _aircon(
    space: SpaceData,
    pp: dict[str, Any],
    default_h: float,
    frozen_on_plan: set[str],
    layer_map: LayerMap,
) -> list[dict[str, Any]]:
    """에어컨 블록 (FR-14). 크기 표로 1way·4way, 평면도 시트에서 꺼진 레이어거나 천장형 크기면 천장에."""
    from interior3d.plan_parser.layer_map import norm_layer

    table = pp.get("aircon_kind_by_size", [])
    out = []
    for it in _block_items(space, ("aircon",)):
        label, ceiling = "에어컨", norm_layer(it.layer) in frozen_on_plan
        for row in table:
            tw, td, name, is_ceiling = row[0], row[1], row[2], bool(row[3])
            if (abs(it.width - tw) <= AIRCON_TOL and abs(it.depth - td) <= AIRCON_TOL) or (
                abs(it.width - td) <= AIRCON_TOL and abs(it.depth - tw) <= AIRCON_TOL
            ):
                label, ceiling = name, ceiling or is_ceiling
                break
        out.append(
            {
                "label": label,
                "position": [round(it.center[0], 1) + 0.0, round(it.center[1], 1) + 0.0, 0],
                "rotation": it.rotation,
                "size": [
                    round(it.width, 1),
                    round(it.depth, 1),
                    float(pp.get("ceiling_aircon_height_mm", 300)) if ceiling else default_h,
                ],
                "size_source": "plan",
                "mount": "ceiling" if ceiling else "floor",
                "_rect": it.rect,
            }
        )
    return out


__all__ = ["BuiltinFound", "InsertRec", "find_builtins", "find_furniture", "is_hidden"]
