"""도면 → 장면 명세 (리비전 0). docs/modules/01-plan-parser.md."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, Point, Polygon

from interior3d.common.ids import make_id, sort_key_min_yx
from interior3d.common.scene_model import SCHEMA_VERSION, Scene, scene_from_dict, validate_semantics
from interior3d.common.settings import Settings, load_settings
from interior3d.common.warnings import Notices
from interior3d.plan_parser.convert import ensure_dxf
from interior3d.plan_parser.layer_map import LayerMap
from interior3d.plan_parser.reader import DrawingData, TextRec, ViewportRec, read_drawing
from interior3d.plan_parser.sheets import (
    Candidate,
    PlanChoice,
    Sheet,
    find_sheets,
    plan_candidates,
    select_plan,
)
from interior3d.plan_parser.walls import PlanGeometry, bbox_filter, polygon_points, reconstruct

PARSER_VERSION = "0.1.0"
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


def _is_area_text(t: str, layer_map: LayerMap) -> bool:
    return any(p.search(t) for p in layer_map.text_patterns.get("area", []))


def _is_dims_or_height(t: str, layer_map: LayerMap) -> bool:
    for key in ("furniture_dims", "ceiling_height", "ceiling_offset"):
        if any(p.search(t) for p in layer_map.text_patterns.get(key, [])):
            return True
    return bool(re.fullmatch(r"[\d\s.,+\-*/×xX:]+", t))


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


def _in_viewport(t: TextRec, vp: ViewportRec) -> bool:
    return abs(t.pos[0] - vp.center[0]) <= vp.width / 2 and abs(t.pos[1] - vp.center[1]) <= vp.height / 2


def _camera_for(room: Polygon, room_id: str, name: str, number: int, eye: float) -> dict[str, Any]:
    """실의 가장 긴 대각선 방향, 눈높이 카메라 초안."""
    pts = list(room.exterior.coords)[:-1]
    inner = room.buffer(-1.0)
    best = None
    for i, a in enumerate(pts):
        for b in pts[i + 1 :]:
            d = math.dist(a, b)
            if best is not None and d <= best[0]:
                continue
            line = LineString([a, b])
            if inner.is_empty or inner.contains(line.interpolate(0.5, normalized=True)):
                best = (d, a, b)
    if best is None:
        c = room.representative_point()
        best = (1.0, (c.x, c.y), pts[0])
    _, a, b = best
    pos = (a[0] + (b[0] - a[0]) * 0.1, a[1] + (b[1] - a[1]) * 0.1)
    tgt = (a[0] + (b[0] - a[0]) * 0.9, a[1] + (b[1] - a[1]) * 0.9)
    if not room.contains(Point(pos)):
        c = room.representative_point()
        pos = (c.x, c.y)
    return {
        "id": make_id("camera", number),
        "name": f"{name} 대각선",
        "room_id": room_id,
        "position": [round(pos[0], 1), round(pos[1], 1), eye],
        "target": [round(tgt[0], 1), round(tgt[1], 1), eye - 200],
        "lens_mm": 20,
    }


def parse_drawing(
    paths: list[Path],
    settings: Settings | None = None,
    layer_map: LayerMap | None = None,
    *,
    project_id: str = "parsed",
    project_name: str | None = None,
    plan_candidate: int | None = None,
    work_dir: Path | None = None,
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
    cameras: list[dict[str, Any]] = []
    name_sources: dict[str, str] = {}
    d = settings["defaults"]
    pp = settings["plan_parser"] if "plan_parser" in settings else {}
    ceiling = float(d["ceiling_height_mm"])
    if choice.candidate is not None:
        b = choice.candidate.box
        m = drawing.model
        segs = bbox_filter(
            [s for s in m.segments if s.role in ("wall", "partition")], lambda s: (s.a, s.b), b
        )
        polys = bbox_filter(
            [p for p in m.polys if p.role in ("wall", "partition", "wall_hatch")], lambda p: p.points, b
        )
        arcs = bbox_filter([a for a in m.arcs if a.role == "door"], lambda a: (a.center,), b)
        win = bbox_filter([s for s in m.segments if s.role == "window"], lambda s: (s.a, s.b), b)
        if any(s.from_arc for s in segs):
            notices.add("PLAN-030", "info", "곡선 벽을 짧은 직선으로 나눠 근사했습니다.")
        geometry = reconstruct(segs, polys, arcs, win, layer_map, notices)

        wall_ids = []
        ordered = sorted(
            range(len(geometry.walls)), key=lambda i: sort_key_min_yx(polygon_points(geometry.walls[i][0]))
        )
        id_of = {}
        for n, i in enumerate(ordered, start=1):
            poly, kind = geometry.walls[i]
            wid = make_id("wall", n)
            id_of[i] = wid
            wall_ids.append(wid)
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

        # 실 이름 (FR-12)
        named: list[tuple[tuple[float, float], str, str]] = [
            (p, t, "plan_sheet") for p, t in _name_texts_from_plan_sheet(choice, layer_map)
        ]
        model_texts = [
            t
            for t in m.texts
            if t.role == "label_text"
            and not _is_area_text(t.text, layer_map)
            and not _is_dims_or_height(t.text, layer_map)
        ]
        rooms_sorted = sorted(geometry.rooms, key=lambda r: sort_key_min_yx(polygon_points(r)))
        finishes = {
            "floor": pp.get("default_floor_finish", "FL-DEFAULT"),
            "wall": pp.get("default_wall_finish", "PT-WHITE-01"),
            "ceiling": pp.get("default_ceiling_finish", "PT-WHITE-01"),
        }
        for n, room in enumerate(rooms_sorted, start=1):
            rid = make_id("room", n)
            inside = [(t, src) for p, t, src in named if room.contains(Point(p))]
            name = None
            if inside:
                name = inside[0][0]
                name_sources[rid] = inside[0][1]
                if len({t for t, _ in inside}) > 1:
                    notices.add(
                        "PLAN-022",
                        "warn",
                        f"실 {rid}에 이름 문자가 여러 개 있습니다 ({', '.join(t for t, _ in inside)}). '{name}'을 썼습니다.",
                        rid,
                    )
            else:
                mt = [t for t in model_texts if room.contains(Point(t.pos))]
                if mt:
                    name = max(mt, key=lambda t: t.height).text.strip()
                    name_sources[rid] = "model_text"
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
            notices.add(
                "PLAN-040",
                "info",
                f"{name}: 입면도와 천장고 문자가 없어 천장고 {ceiling:,.0f}mm 기본값을 사용했습니다.",
                rid,
            )
            cameras.append(_camera_for(room, rid, name, n, float(d["eye_height_mm"])))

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
        "furniture": [],
        "builtins": [],
        "elevations": [],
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
    issues = validate_semantics(scene_dict)
    if issues:
        raise ParseError("해석 결과 값 검사 실패: " + "; ".join(i.message_ko for i in issues))
    scene = scene_from_dict(scene_dict)
    frozen = {
        f"{s.layout}:{s.title or s.kind}": sorted({f for v in s.viewports for f in v.frozen}) for s in sheets
    }
    return ParseResult(scene, drawing, sheets, choice, geometry, notices, frozen, name_sources)


def parse(
    paths: list[Path], settings: Settings | None = None, layer_map: LayerMap | None = None, **kw: Any
) -> Scene:
    """도면을 해석해 장면 명세(리비전 0)를 돌려준다 (01 지시서 3장의 함수)."""
    return parse_drawing(paths, settings, layer_map, **kw).scene
