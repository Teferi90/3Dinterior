"""도면 → 장면 명세 (리비전 0). docs/modules/01-plan-parser.md."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, Point, Polygon

from interior3d.common.ids import make_id, sort_key_min_yx
from interior3d.common.scene_model import SCHEMA_VERSION, Scene, scene_from_dict, validate_semantics
from interior3d.common.settings import Settings, load_settings
from interior3d.common.warnings import Notices
from interior3d.plan_parser.cameras import draft_camera
from interior3d.plan_parser.ceiling import (
    ceiling_texts,
    ceiling_value,
    find_lights,
    find_zones,
    offset_value,
    read_schedule,
    resolve_ceilings,
)
from interior3d.plan_parser.ceiling_section import cabinet_height, cove_items, read_coves
from interior3d.plan_parser.convert import ensure_dxf
from interior3d.plan_parser.elevations import (
    apply_elevations,
    ceiling_drop,
    ceiling_step,
    find_elevations,
    room_ceiling,
    room_seen_by,
)
from interior3d.plan_parser.finishes import floor_notes, wallpaper_notes
from interior3d.plan_parser.furniture import find_builtins, find_furniture
from interior3d.plan_parser.layer_map import LayerMap, norm_layer
from interior3d.plan_parser.reader import DrawingData, SpaceData, TextRec, ViewportRec, read_drawing
from interior3d.plan_parser.reapply import reapply
from interior3d.plan_parser.room_names import area_tags, balconies, is_room_word, match_tags
from interior3d.plan_parser.sheets import (
    Candidate,
    PlanChoice,
    Sheet,
    find_sheets,
    plan_candidates,
    select_plan,
)
from interior3d.plan_parser.walls import PlanGeometry, bbox_filter, polygon_points, reconstruct

#: 평면 후보 상자 밖으로 이만큼까지 같은 평면의 도형으로 본다
CLIP_MARGIN_MM = 1000.0

PARSER_VERSION = "0.5.0"
#: 모르는 레이어에 도형이 이만큼 많으면 대응표 보강 안내 (FR-2)
UNKNOWN_LAYER_MIN = 100


class ParseError(RuntimeError):
    """해석 결과를 저장할 수 없음 (스키마·값 검사 실패 등)."""


@dataclass
class ParseResult:
    """해석 결과와 보고서용 정보."""

    scene: Scene
    drawing: DrawingData
    sheets: list[Sheet]
    choice: PlanChoice
    geometry: PlanGeometry | None
    notices: Notices
    frozen_by_sheet: dict[str, list[str]] = field(default_factory=dict)
    name_sources: dict[str, str] = field(default_factory=dict)
    reapplied: list[str] = field(default_factory=list)


def _is_area_text(t: str, layer_map: LayerMap) -> bool:
    return any(p.search(t) for p in layer_map.text_patterns.get("area", []))


def _is_dims_or_height(t: str, layer_map: LayerMap) -> bool:
    for key in ("furniture_dims", "ceiling_height", "ceiling_offset"):
        if any(p.search(t) for p in layer_map.text_patterns.get(key, [])):
            return True
    return bool(re.fullmatch(r"[\d\s.,+\-*/×xX:]+|[hwdHWD]\s*:?\s*\d+", t.strip()))


def _name_texts_from_plan_sheet(
    choice: PlanChoice, layer_map: LayerMap
) -> list[tuple[tuple[float, float], str]]:
    """평면도 시트 뷰포트 안의 배치 공간 문자 → 모형 좌표 (FR-12 ①)."""
    out = []
    if choice.plan_sheet is None:
        return out
    for vp in choice.plan_sheet.viewports:
        for t in choice.plan_sheet.texts:
            if t.role not in ("label_text", None):
                continue
            if not _in_viewport(t, vp):
                continue
            if _is_area_text(t.text, layer_map) or _is_dims_or_height(t.text, layer_map):
                continue
            if layer_map.sheet_kind(t.text):
                continue
            out.append((vp.to_model(t.pos), t.text.strip()))
    return out


def _plan_sheet_labels(choice: PlanChoice, m: SpaceData, layer_map: LayerMap) -> list[TextRec]:
    """평면도 시트의 뷰포트 위에 적은 문자(가구·가전 이름) → 모형 좌표의 문자."""
    if choice.plan_sheet is None or choice.viewport is None:
        return []
    vp = choice.viewport
    drawn = {(t.text, round(t.pos[0], -2), round(t.pos[1], -2)) for t in m.texts}
    out = []
    for t in choice.plan_sheet.texts:
        if t.role != "label_text" or not _in_viewport(t, vp):
            continue
        p = vp.to_model(t.pos)
        if (t.text, round(p[0], -2), round(p[1], -2)) not in drawn:
            out.append(replace(t, pos=p))
    return out


def _spec_texts(choice: PlanChoice, layer_map: LayerMap) -> list[str]:
    """평면도 시트 여백의 제품 사양 문자 (`*김치냉장고 w595*h1853*d688`)."""
    if choice.plan_sheet is None:
        return []
    pats = layer_map.text_patterns.get("furniture_dims_lettered", [])
    texts = (t.text for t in choice.plan_sheet.texts if t.role == "label_text")
    return sorted({t for t in texts if any(len(p.findall(t)) >= 3 for p in pats)})


def _in_viewport(t: TextRec, vp: ViewportRec) -> bool:
    return abs(t.pos[0] - vp.center[0]) <= vp.width / 2 and abs(t.pos[1] - vp.center[1]) <= vp.height / 2


def _clip(space: SpaceData, b: tuple[float, float, float, float]) -> SpaceData:
    """최종 평면 후보 상자 안(여유 1m)의 도형만 담은 공간."""
    out = SpaceData(name=space.name)
    out.segments = bbox_filter(space.segments, lambda s: (s.a, s.b), b, CLIP_MARGIN_MM)
    out.arcs = bbox_filter(space.arcs, lambda a: (a.center,), b, CLIP_MARGIN_MM)
    out.polys = bbox_filter(space.polys, lambda p: p.points, b, CLIP_MARGIN_MM)
    out.texts = bbox_filter(space.texts, lambda t: (t.pos,), b, CLIP_MARGIN_MM)
    out.inserts = bbox_filter(space.inserts, lambda i: (i.insert,), b, CLIP_MARGIN_MM)
    out.circles = bbox_filter(space.circles, lambda c: (c.center,), b, CLIP_MARGIN_MM)
    return out


def _furniture_marks(m: SpaceData, reach: float = 300.0):
    """점이 가구·붙박이·위생도기 도형에서 reach 이내인가를 묻는 함수."""
    from shapely.strtree import STRtree

    geoms = [
        LineString([s.a, s.b])
        for s in m.segments
        if s.role in ("furniture", "builtin", "sanitary", "aircon") and s.length > 0
    ]
    geoms += [
        Polygon(i.outline) for i in m.inserts if i.outline and i.role in ("furniture", "builtin", "sanitary")
    ]
    if not geoms:
        return lambda p: False
    tree = STRtree(geoms)

    def near(p: tuple[float, float]) -> bool:
        pt = Point(p)
        return any(geoms[int(j)].distance(pt) <= reach for j in tree.query(pt.buffer(reach)))

    return near


def _room_of(p: Point, rooms: dict[str, Polygon]) -> str | None:
    return next((rid for rid, poly in rooms.items() if poly.contains(p)), None)


def _names_from_elevation_sheets(sheets: list[Sheet], rooms: dict[str, Polygon]) -> dict[str, str]:
    """입면 시트 제목의 실 이름 → 그 시트 뷰포트들이 보여 주는 모형 영역과 가장 많이 겹치는 실 (FR-12 ②)."""
    names: dict[str, list[str]] = {}
    # 같은 이름의 시트가 여러 장이면 모아서 본다 (복사한 시트에 다른 실의 뷰포트가 남아 있기도 함: 실제 도면 2)
    views: dict[str, list[ViewportRec]] = {}
    for sh in sheets:
        if sh.kind == "elevation" and sh.room_name:
            views.setdefault(sh.room_name, []).extend(sh.viewports)
    for name, vps in views.items():
        rid = room_seen_by(vps, rooms)
        if rid:
            names.setdefault(rid, []).append(name)
    # 벽 없이 이어진 공간(거실·주방·복도)은 이름을 함께 적는다
    return {rid: "·".join(ns) for rid, ns in names.items()}


def parse_drawing(
    paths: list[Path],
    settings: Settings | None = None,
    layer_map: LayerMap | None = None,
    *,
    project_id: str = "parsed",
    project_name: str | None = None,
    plan_candidate: int | None = None,
    work_dir: Path | None = None,
    previous: dict[str, Any] | None = None,
) -> ParseResult:
    """도면을 해석해 장면 명세와 보고서 정보를 돌려준다. 1단계는 첫 파일만 평면으로 쓴다."""
    settings = settings or load_settings()
    layer_map = layer_map or LayerMap.load(
        settings.path("layer_map") if settings.get("paths", "layer_map") else None
    )
    notices = Notices()
    paths = [Path(p) for p in paths]
    dxf = ensure_dxf(paths[0], settings, notices, work_dir=work_dir)
    drawing = read_drawing(dxf, layer_map)

    sheets = [s for layout in drawing.layouts for s in find_sheets(layout, layer_map)]
    candidates: list[Candidate] = plan_candidates(drawing.model)
    choice = select_plan(candidates, sheets, notices, override=plan_candidate)

    # 대응표에 없는 레이어에 도형이 많음 (FR-2)
    counts = drawing.model.layer_counts + sum(
        (ly.layer_counts for ly in drawing.layouts), start=drawing.model.layer_counts.__class__()
    )
    for layer, n in sorted(counts.items()):
        if n >= UNKNOWN_LAYER_MIN and not layer_map.is_known(layer):
            notices.add(
                "PLAN-091",
                "info",
                f"레이어 '{layer}'에 도형이 {n}개 있지만 레이어 대응표에 없어 읽지 않았습니다. 필요한 레이어면 대응표에 추가하세요.",
                layer,
            )

    geometry = None
    walls_out: list[dict[str, Any]] = []
    openings_out: list[dict[str, Any]] = []
    rooms_out: list[dict[str, Any]] = []
    furniture_out: list[dict[str, Any]] = []
    builtins_out: list[dict[str, Any]] = []
    elevations_out: list[dict[str, Any]] = []
    lights_out: list[dict[str, Any]] = []
    cameras: list[dict[str, Any]] = []
    name_sources: dict[str, str] = {}
    d = settings["defaults"]
    pp = settings["plan_parser"] if "plan_parser" in settings else {}
    ceiling = float(d["ceiling_height_mm"])
    layouts = {ly.name: ly for ly in drawing.layouts}
    if choice.candidate is not None:
        b = choice.candidate.box
        m = _clip(drawing.model, b)
        segs = [s for s in m.segments if s.role in ("wall", "partition")]
        polys = [p for p in m.polys if p.role in ("wall", "partition", "wall_hatch")]
        arcs = [a for a in m.arcs if a.role == "door"]
        win = [s for s in m.segments if s.role == "window"]
        door_segs = [s for s in m.segments if s.role == "door"]
        if any(s.from_arc for s in segs):
            notices.add("PLAN-030", "info", "곡선 벽을 짧은 직선으로 나눠 근사했습니다.")
        outer_arcs = [a for a in m.arcs if a.role in ("wall", "window") and not a.in_block]
        geometry = reconstruct(segs, polys, arcs, win, layer_map, notices, door_segs, outer_arcs)

        ordered = sorted(
            range(len(geometry.walls)), key=lambda i: sort_key_min_yx(polygon_points(geometry.walls[i][0]))
        )
        id_of = {}
        wall_polys: dict[str, Polygon] = {}
        for n, i in enumerate(ordered, start=1):
            poly, kind = geometry.walls[i]
            wid = make_id("wall", n)
            id_of[i] = wid
            wall_polys[wid] = poly
            walls_out.append(
                {
                    "id": wid,
                    "kind": kind,
                    "outline": polygon_points(poly),
                    "height": ceiling,
                    "height_source": "default",
                }
            )
        doors = sorted(
            [o for o in geometry.openings if o.type == "door"],
            key=lambda o: (round(o.center[1]), round(o.center[0])),
        )
        wins = sorted(
            [o for o in geometry.openings if o.type == "window"],
            key=lambda o: (round(o.center[1]), round(o.center[0])),
        )
        for kind, items in (("door", doors), ("window", wins)):
            for n, o in enumerate(items, start=1):
                host = next((p for p in o.pieces if p in id_of), None)
                if host is None:
                    continue
                item: dict[str, Any] = {
                    "id": make_id(kind, n),
                    "type": kind,
                    "wall_id": id_of[host],
                    "center": [round(o.center[0], 1) + 0.0, round(o.center[1], 1) + 0.0],
                    "rotation": round(o.rotation, 3),
                    "width": round(o.width, 1),
                    "sill_height": 0 if kind == "door" else float(d["window_sill_mm"]),
                    "head_height": float(d["door_height_mm"] if kind == "door" else d["window_head_mm"]),
                    "height_source": "default",
                }
                if kind == "door":
                    item["swing"] = o.swing or "none"
                openings_out.append(item)

        # 실과 이름 (FR-12): ① 평면도 시트 문자 ② 입면 시트 제목 ③ 모형 공간 문자
        # 가구 옆 문자(`55인치tv` 같은 가구 이름)는 입면 시트 제목보다 뒤로 미룬다
        near_furniture = _furniture_marks(m)
        named: list[tuple[tuple[float, float], str, str, bool]] = [
            (p, t, "plan_sheet", near_furniture(p)) for p, t in _name_texts_from_plan_sheet(choice, layer_map)
        ]
        model_texts = [
            t
            for t in m.texts
            if t.role == "label_text"
            and not _is_area_text(t.text, layer_map)
            and not _is_dims_or_height(t.text, layer_map)
            and not near_furniture(t.pos)
        ]
        rooms_sorted = sorted(geometry.rooms, key=lambda r: sort_key_min_yx(polygon_points(r)))
        room_polys = {make_id("room", n): r for n, r in enumerate(rooms_sorted, start=1)}
        elev_names = _names_from_elevation_sheets(sheets, room_polys)
        room_words = layer_map.data.get("room_name_words")
        tag_names: dict[str, str] = {}
        if choice.plan_sheet is not None and choice.viewport is not None:
            tag_names = match_tags(area_tags(choice.plan_sheet.texts, choice.viewport), room_polys, notices)
        balcony_ids = balconies(room_polys, openings_out)
        finishes = {
            "floor": pp.get("default_floor_finish", "FL-DEFAULT"),
            "wall": pp.get("default_wall_finish", "PT-WHITE-01"),
            "ceiling": pp.get("default_ceiling_finish", "PT-WHITE-01"),
        }
        for n, (rid, room) in enumerate(room_polys.items(), start=1):
            inside = [(t, src) for p, t, src, near in named if room.contains(Point(p)) and not near]
            if not inside and rid not in elev_names:
                # 가구 옆 문자는 방 이름처럼 보일 때만 (`세탁기`는 가구 이름)
                inside = [
                    (t, src)
                    for p, t, src, _ in named
                    if room.contains(Point(p)) and is_room_word(t, room_words)
                ]
            name = None
            if rid in tag_names:
                name = tag_names[rid]
                name_sources[rid] = "plan_sheet"
            elif inside:
                name = inside[0][0]
                name_sources[rid] = inside[0][1]
                if len({t for t, _ in inside}) > 1:
                    notices.add(
                        "PLAN-022",
                        "warn",
                        f"실 {rid}에 이름 문자가 여러 개 있습니다 ({', '.join(t for t, _ in inside)}). '{name}'을 썼습니다.",
                        rid,
                    )
            elif rid in elev_names:
                name = elev_names[rid]
                name_sources[rid] = "elevation_sheet"
            else:
                mt = [
                    t for t in model_texts if room.contains(Point(t.pos)) and is_room_word(t.text, room_words)
                ]
                if mt:
                    name = max(mt, key=lambda t: t.height).text.strip()
                    name_sources[rid] = "model_text"
            if not name and rid in balcony_ids:
                name = f"발코니-{sorted(balcony_ids).index(rid) + 1}"
                name_sources[rid] = "shape"
                notices.add(
                    "PLAN-025",
                    "info",
                    f"실 {rid}에는 이름 문자가 없고 바깥 창과 안쪽 창이 함께 있어 '{name}'로 이름 붙였습니다.",
                    rid,
                )
            if not name:
                name = f"실-{n}"
                notices.add(
                    "PLAN-020", "warn", f"실 {rid}의 이름 문자를 찾지 못해 '{name}'으로 붙였습니다.", rid
                )
            rooms_out.append(
                {
                    "id": rid,
                    "name": name,
                    "outline": polygon_points(room),
                    "ceiling_height": ceiling,
                    "ceiling_source": "default",
                    "finishes": dict(finishes),
                }
            )
        room_by_id = {r["id"]: r for r in rooms_out}
        room_names = {r["id"]: r["name"] for r in rooms_out}

        # 천장고 문자 (FR-15) → 입면 (FR-16·17)
        per_room, general = resolve_ceilings(ceiling_texts(m, sheets, layer_map), room_polys, notices)
        for rid, r in room_by_id.items():
            v = per_room.get(rid, general)
            if v is not None:
                r["ceiling_height"], r["ceiling_source"] = v, "plan"
        opening_roles = set(layer_map.data.get("elevation_opening_roles", ["elevation_opening"]))
        elevs = find_elevations(sheets, layouts, opening_roles)
        elevations_out, elev_heights, elev_notes = apply_elevations(
            elevs, rooms_out, room_polys, wall_polys, openings_out, notices
        )
        for rid, hs in elev_heights.items():
            room_by_id[rid]["ceiling_height"] = room_ceiling(hs)
            room_by_id[rid]["ceiling_source"] = "elevation"
        for sh in sheets:
            if sh.kind == "elevation" and sh.room_name and sh.room_name not in room_names.values():
                mine = [e for e in elevs if e.sheet is sh and e.viewport is not None]
                if mine and not any(e.room_id for e in mine):
                    notices.add(
                        "PLAN-045",
                        "warn",
                        f"입면 시트 '{sh.room_name}'의 실 이름을 평면에서 찾지 못했습니다.",
                    )
        covered_walls = {w for e in elevations_out if e.get("matched") for w in e.get("wall_ids", [])}
        for r in rooms_out:
            if r["ceiling_source"] != "elevation":
                why = "천장고 문자" if r["ceiling_source"] == "plan" else "기본값"
                notices.add(
                    "PLAN-040",
                    "info",
                    f"{r['name']}: 입면도가 없어 {why}로 천장고 {r['ceiling_height']:,.0f}mm를 썼습니다.",
                    r["id"],
                )
        # 벽 높이 = 닿은 실 중 가장 높은 천장 (FR-17)
        for w in walls_out:
            touching = [
                room_by_id[rid]
                for rid, poly in room_polys.items()
                if wall_polys[w["id"]].buffer(1.0).intersection(poly.exterior).length > 100
            ]
            if touching:
                top = max(touching, key=lambda r: r["ceiling_height"])
                w["height"], w["height_source"] = top["ceiling_height"], top["ceiling_source"]
        wall_h = {w["id"]: w["height"] for w in walls_out}
        for o in openings_out:
            o["head_height"] = min(o["head_height"], wall_h[o["wall_id"]])
            if o["sill_height"] >= o["head_height"]:
                o["sill_height"] = 0 if o["type"] == "door" else round(o["head_height"] / 2, 1)
            if o["height_source"] == "default" and o["wall_id"] in covered_walls:
                notices.add(
                    "PLAN-041",
                    "warn",
                    f"{o['id']}({'문' if o['type'] == 'door' else '창'})의 높이를 입면도에서 찾지 못해 기본값을 썼습니다.",
                    o["id"],
                )
            elif o["height_source"] == "default" and o["type"] == "window" and elevations_out:
                notices.add(
                    "PLAN-041",
                    "info",
                    f"{o['id']}(창)이 보이는 입면도가 없어 기본 높이(아래 {o['sill_height']:,.0f}mm, "
                    f"위 {o['head_height']:,.0f}mm)를 썼습니다.",
                    o["id"],
                )

        # 우물천장 (FR-15b)
        def step_of(rid: str, zone: Polygon) -> float | None:
            base = room_by_id[rid]["ceiling_height"]
            level = ceiling_step(elevs, rid, zone, base) or ceiling_drop(elevs, rid, zone, base)
            return None if level is None else level - base

        cove_lights: list[dict[str, Any]] = []

        for rid, zone, dz, source in find_zones(m, room_polys, layer_map, notices, step_of):
            r = room_by_id[rid]
            r.setdefault("ceiling_zones", []).append(
                {
                    "outline": polygon_points(zone),
                    "height": round(r["ceiling_height"] + dz, 1),
                    "height_source": source,
                }
            )
            if dz <= 0:
                continue
            # 우물 옆면의 간접조명 단 (FR-15g)
            coves, conflict = read_coves(elevs, rid, zone, r["ceiling_height"], r["ceiling_height"] + dz)
            if conflict:
                notices.add(
                    "PLAN-048",
                    "warn",
                    f"{r['name']}: 마주 보는 입면도에서 간접조명 단의 치수가 서로 다릅니다. 먼저 찾은 입면도의 치수를 썼습니다.",
                    rid,
                )
            parts, cove_lamps = cove_items(coves, zone, r["ceiling_height"] + dz)
            for outline, lo, hi in parts:
                r.setdefault("ceiling_parts", []).append(
                    {
                        "outline": polygon_points(outline),
                        "bottom": round(lo, 1),
                        "top": round(hi, 1),
                        "height_source": "elevation",
                    }
                )
            cove_lights.extend({**lamp, "room_id": rid} for lamp in cove_lamps)
            if coves:
                notices.add(
                    "PLAN-049",
                    "info",
                    f"{r['name']}: 입면도 단면에서 우물천장 {len(coves)}변의 간접조명 단을 읽었습니다"
                    f" (조명 {len(cove_lamps)}줄).",
                    rid,
                )

        # 붙박이 (FR-13a), 가구·에어컨 (FR-13·14)
        f_texts = [
            t
            for t in [*m.texts, *_plan_sheet_labels(choice, m, layer_map)]
            if t.role in ("label_text", "builtin", "furniture")
            and not _is_area_text(t.text, layer_map)
            and ceiling_value(t.text, layer_map) is None
            and offset_value(t.text, layer_map) is None
        ]
        found_b, used_handles, used_texts = find_builtins(m, f_texts, layer_map, notices, geometry.wall_union)
        heights_by_kind = pp.get("builtin_height_mm", {})
        for n, bf in enumerate(
            sorted(found_b, key=lambda x: sort_key_min_yx(polygon_points(x.outline))), start=1
        ):
            rid = _room_of(bf.outline.centroid, room_polys)
            ch = room_by_id[rid]["ceiling_height"] if rid else ceiling
            bottom = float(pp.get("wall_cabinet_bottom_mm", 1450)) if bf.kind == "wall_cabinet" else 0.0
            h = float(heights_by_kind.get(bf.kind, 0) or 0) or (ch - bottom)
            item = {
                "id": make_id("builtin", n),
                "kind": bf.kind,
                "label": bf.label,
                "outline": polygon_points(bf.outline),
                "bottom": bottom,
                "height": round(h, 1),
                "height_source": "default",
                "finish": pp.get("default_builtin_finish", "FM-WHITE-01"),
                "symbol": bf.symbol,
            }
            if rid:
                item["room_id"] = rid
            builtins_out.append(item)
        frozen_plan = {norm_layer(x) for x in (choice.viewport.frozen if choice.viewport else [])}
        found_f = find_furniture(
            m,
            f_texts,
            used_texts,
            used_handles,
            layer_map,
            pp,
            float(d.get("furniture_height_mm", 750)),
            frozen_plan,
            notices,
            _spec_texts(choice, layer_map),
            geometry.wall_union,
            lambda rect, rotation: cabinet_height(elevs, _room_of(rect.centroid, room_polys), rect, rotation),
        )
        found_f.sort(key=lambda f: sort_key_min_yx(f["_rect"]))
        for n, f in enumerate(found_f, start=1):
            rect = f.pop("_rect")
            rid = _room_of(Polygon(rect).centroid, room_polys)
            item = {"id": make_id("furniture", n), **f}
            if rid:
                item["room_id"] = rid
            furniture_out.append(item)

        # 조명 (FR-15e)
        ceilings = {r["id"]: r["ceiling_height"] for r in rooms_out}
        zones = [
            (r["id"], Polygon(z["outline"]), z["height"] - r["ceiling_height"])
            for r in rooms_out
            for z in r.get("ceiling_zones", [])
        ]
        found_l = find_lights(
            m, room_polys, ceilings, zones, read_schedule(drawing.layouts), pp, ceiling, notices
        )
        k = int(_cove_kelvin(found_l, pp))
        found_l += [{**li, "color_temp_k": k} for li in cove_lights]
        found_l.sort(key=lambda x: (round(x["position"][1]), round(x["position"][0])))
        for n, li in enumerate(found_l, start=1):
            lights_out.append({"id": make_id("light", n), **li})

        # 마감 메모: 바닥 무늬 (FR-15c), 도배마감 시트 (FR-15d), 입면 마감 문자 (FR-15f)
        floor = floor_notes(
            m, room_polys, float(pp.get("floor_pattern_cover_ratio", 0.5)), notices, room_names
        )
        fill_layers = (
            {norm_layer(x) for x in layer_map.roles.get("wallpaper_marks", None).extra.get("fill_layers", [])}
            if "wallpaper_marks" in layer_map.roles
            else set()
        )
        wall_notes = wallpaper_notes(
            sheets,
            layouts,
            room_polys,
            wall_polys,
            fill_layers,
            notices,
            [s for s in m.segments if s.role in ("ceiling_marks", "ceiling_line")] + geometry.hidden,
        )
        for r in rooms_out:
            notes = []
            if r["id"] in floor:
                notes.append(floor[r["id"]])
            notes.extend(wall_notes.get(r["id"], []))
            for en in elev_notes:
                if en["room_id"] == r["id"]:
                    note = {k: v for k, v in en.items() if k != "room_id"}
                    if note not in notes:
                        notes.append(note)
            if notes:
                r["finish_notes"] = notes

        for n, (rid, room) in enumerate(room_polys.items(), start=1):
            name, eye = room_by_id[rid]["name"], float(d["eye_height_mm"])
            cameras.append(draft_camera(room, rid, name, n, eye, furniture_out, builtins_out, openings_out))

    r = settings["render"]
    scene_dict: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "project": {"id": project_id, "name": project_name or paths[0].stem},
        "units": "mm",
        "source": {
            "files": [p.name for p in paths],
            "parser_version": PARSER_VERSION,
            "parsed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        },
        "revision": {
            "number": 0,
            "parent": None,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "created_by": "plan_parser",
            "changes": [],
        },
        "defaults": {
            "ceiling_height": ceiling,
            "door_height": float(d["door_height_mm"]),
            "window_sill": float(d["window_sill_mm"]),
            "window_head": float(d["window_head_mm"]),
        },
        "walls": walls_out,
        "openings": openings_out,
        "rooms": rooms_out,
        "furniture": furniture_out,
        "builtins": builtins_out,
        "elevations": elevations_out,
        **({"lights": lights_out} if lights_out else {}),
        "cameras": cameras,
        "render": {
            "width": int(r["width_px"]),
            "height": int(r["height_px"]),
            "engine": "CYCLES",
            "samples": int(r["samples"]),
            "lighting_preset": "day",
            "denoise": True,
        },
        "warnings": notices.to_list(),
    }
    reapplied: list[str] = reapply(scene_dict, previous) if previous else []
    issues = validate_semantics(scene_dict)
    if issues:
        raise ParseError("해석 결과 값 검사 실패: " + "; ".join(i.message_ko for i in issues))
    scene = scene_from_dict(scene_dict)
    frozen = {
        f"{s.layout}:{s.title or s.kind}": sorted({f for v in s.viewports for f in v.frozen}) for s in sheets
    }
    return ParseResult(scene, drawing, sheets, choice, geometry, notices, frozen, name_sources, reapplied)


def _cove_kelvin(lights: list[dict[str, Any]], pp: dict[str, Any]) -> float:
    """간접조명 색온도: 기호표와 이어지지 않으므로 도면 조명에서 가장 많은 값."""
    temps = [li["color_temp_k"] for li in lights if li.get("color_temp_k")]
    return max(set(temps), key=temps.count) if temps else pp.get("default_color_temp_k", 3000)


def parse(
    paths: list[Path], settings: Settings | None = None, layer_map: LayerMap | None = None, **kw: Any
) -> Scene:
    """도면을 해석해 장면 명세(리비전 0)를 돌려준다 (01 지시서 3장의 함수)."""
    return parse_drawing(paths, settings, layer_map, **kw).scene
