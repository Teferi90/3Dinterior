"""DXF 읽기: 모형·배치 공간 도형을 역할이 붙은 단순한 기록으로 펼친다 (블록은 풀어서)."""

from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ezdxf import bbox as ezbbox
from ezdxf import path as ezpath
from ezdxf import recover
from ezdxf.document import Drawing
from ezdxf.entities import DXFGraphic, Insert
from ezdxf.layouts import BaseLayout

from interior3d.plan_parser.layer_map import LayerMap

log = logging.getLogger(__name__)

Pt = tuple[float, float]
#: 곡선 벽을 근사할 때 최소 선분 수 (FR 비범위: 곡선 벽은 선분 8개 이상으로)
ARC_MIN_SEGMENTS = 8
MAX_BLOCK_DEPTH = 4


@dataclass
class Seg:
    a: Pt
    b: Pt
    layer: str
    role: str | None
    linetype: str
    handle: str
    from_arc: bool = False

    @property
    def length(self) -> float:
        return math.dist(self.a, self.b)


@dataclass
class ArcRec:
    center: Pt
    radius: float
    start_angle: float
    end_angle: float
    layer: str
    role: str | None
    handle: str

    def point(self, angle_deg: float) -> Pt:
        a = math.radians(angle_deg)
        return (self.center[0] + self.radius * math.cos(a), self.center[1] + self.radius * math.sin(a))

    @property
    def span(self) -> float:
        return (self.end_angle - self.start_angle) % 360 or 360.0


@dataclass
class TextRec:
    pos: Pt
    text: str
    layer: str
    role: str | None
    height: float
    handle: str


@dataclass
class PolyRec:
    """닫힌 다각형 (닫힌 폴리라인, 해치 경계)."""

    points: list[Pt]
    layer: str
    role: str | None
    handle: str
    solid: bool = False


@dataclass
class InsertRec:
    name: str
    insert: Pt
    rotation: float
    bbox: tuple[float, float, float, float] | None
    layer: str
    role: str | None
    handle: str


@dataclass
class ViewportRec:
    center: Pt
    width: float
    height: float
    view_center: Pt
    view_height: float
    twist: float
    frozen: list[str]
    handle: str

    @property
    def scale(self) -> float:
        return self.height / self.view_height if self.view_height else 1.0

    def to_model(self, p: Pt) -> Pt:
        """종이 좌표 → 모형 좌표 (FR-6). 보기 중심은 화면 좌표계(DCS), twist만큼 돌려 모형으로."""
        dx = (p[0] - self.center[0]) / self.scale + self.view_center[0]
        dy = (p[1] - self.center[1]) / self.scale + self.view_center[1]
        a = math.radians(self.twist)
        return (dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a))

    def to_paper(self, m: Pt) -> Pt:
        """모형 좌표 → 종이 좌표."""
        a = math.radians(-self.twist)
        dx, dy = m[0] * math.cos(a) - m[1] * math.sin(a), m[0] * math.sin(a) + m[1] * math.cos(a)
        return (
            self.center[0] + (dx - self.view_center[0]) * self.scale,
            self.center[1] + (dy - self.view_center[1]) * self.scale,
        )

    def model_box(self) -> tuple[float, float, float, float]:
        """뷰포트가 보여 주는 모형 영역의 외접 사각형."""
        hw, hh = self.width / 2, self.height / 2
        corners = [
            self.to_model((self.center[0] + sx * hw, self.center[1] + sy * hh))
            for sx in (-1, 1)
            for sy in (-1, 1)
        ]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        return (min(xs), min(ys), max(xs), max(ys))


@dataclass
class SpaceData:
    """한 공간(모형 또는 배치 하나)의 펼친 도형."""

    name: str
    segments: list[Seg] = field(default_factory=list)
    arcs: list[ArcRec] = field(default_factory=list)
    texts: list[TextRec] = field(default_factory=list)
    polys: list[PolyRec] = field(default_factory=list)
    inserts: list[InsertRec] = field(default_factory=list)
    viewports: list[ViewportRec] = field(default_factory=list)
    layer_counts: Counter[str] = field(default_factory=Counter)
    curved_walls: list[str] = field(default_factory=list)


@dataclass
class DrawingData:
    model: SpaceData
    layouts: list[SpaceData]
    source: Path


def read_dxf(path: Path) -> Drawing:
    """DXF를 `ezdxf.recover`로 읽는다 (손상된 파일도 최대한)."""
    doc, auditor = recover.readfile(str(path))
    if auditor.has_errors:
        log.info("DXF 복구 중 오류 %d건 (%s)", len(auditor.errors), path.name)
    return doc


def _linetype(e: DXFGraphic, doc: Drawing, parent_lt: str | None) -> str:
    lt = (e.dxf.get("linetype") or "BYLAYER").upper()
    if lt == "BYBLOCK" and parent_lt:
        return parent_lt
    if lt == "BYLAYER":
        layer = e.dxf.get("layer", "0")
        if layer in doc.layers:
            return (doc.layers.get(layer).dxf.get("linetype") or "CONTINUOUS").upper()
        return "CONTINUOUS"
    return lt


def _flatten(
    entities: Iterator[DXFGraphic],
    doc: Drawing,
    depth: int = 0,
    parent_layer: str | None = None,
    parent_lt: str | None = None,
) -> Iterator[tuple[DXFGraphic, str, str, str]]:
    """(도형, 실제 레이어, 선 종류, 원본 핸들). 블록 안 '0' 레이어 도형은 블록 참조의 레이어를 받는다."""
    for e in entities:
        layer = e.dxf.get("layer", "0")
        if parent_layer is not None and layer == "0":
            layer = parent_layer
        lt = _linetype(e, doc, parent_lt)
        handle = e.dxf.get("handle") or ""
        if isinstance(e, Insert) and depth < MAX_BLOCK_DEPTH:
            yield e, layer, lt, handle
            try:
                children = list(e.virtual_entities())
            except Exception as ex:  # 손상된 블록은 건너뜀
                log.debug("블록 %s를 풀지 못함: %s", e.dxf.get("name"), ex)
                continue
            for child, cl, clt, _ in _flatten(iter(children), doc, depth + 1, layer, lt):
                yield child, cl, clt, handle
        else:
            yield e, layer, lt, handle


def _xy(v) -> Pt:
    return (float(v[0]), float(v[1]))


def _arc_points(center: Pt, r: float, a0: float, a1: float) -> list[Pt]:
    span = (a1 - a0) % 360 or 360.0
    n = max(ARC_MIN_SEGMENTS, int(math.ceil(span / 10)))
    return [
        (
            center[0] + r * math.cos(math.radians(a0 + span * i / n)),
            center[1] + r * math.sin(math.radians(a0 + span * i / n)),
        )
        for i in range(n + 1)
    ]


def read_space(
    layout: BaseLayout, doc: Drawing, layer_map: LayerMap, name: str, paper: bool = False
) -> SpaceData:
    """한 공간의 도형을 펼친다."""
    data = SpaceData(name=name)
    for e, layer, lt, handle in _flatten(iter(layout), doc):
        data.layer_counts[layer] += 1
        role = layer_map.role_of(layer)
        t = e.dxftype()
        try:
            if t == "LINE":
                data.segments.append(Seg(_xy(e.dxf.start), _xy(e.dxf.end), layer, role, lt, handle))
            elif t in ("LWPOLYLINE", "POLYLINE"):
                closed = bool(e.closed) if t == "LWPOLYLINE" else bool(e.is_closed)
                if closed:
                    pts = [_xy(p) for p in ezpath.make_path(e).flattening(5)]
                    if len(pts) >= 4:
                        data.polys.append(
                            PolyRec(pts[:-1] if pts[0] == pts[-1] else pts, layer, role, handle)
                        )
                for sub in e.virtual_entities():
                    if sub.dxftype() == "LINE":
                        data.segments.append(
                            Seg(_xy(sub.dxf.start), _xy(sub.dxf.end), layer, role, lt, handle)
                        )
                    elif sub.dxftype() == "ARC":
                        _add_arc(data, sub, layer, role, lt, handle)
            elif t == "ARC":
                _add_arc(data, e, layer, role, lt, handle)
            elif t in ("TEXT", "MTEXT", "ATTRIB"):
                text = e.plain_text() if t == "MTEXT" else e.dxf.get("text", "")
                text = text.strip()
                if text:
                    height = float(e.dxf.get("char_height" if t == "MTEXT" else "height", 0) or 0)
                    data.texts.append(TextRec(_xy(e.dxf.insert), text, layer, role, height, handle))
            elif t == "HATCH":
                solid = bool(e.dxf.get("solid_fill", 0))
                for p in ezpath.from_hatch(e):
                    pts = [_xy(v) for v in p.flattening(5)]
                    if len(pts) >= 4:
                        data.polys.append(
                            PolyRec(pts[:-1] if pts[0] == pts[-1] else pts, layer, role, handle, solid=solid)
                        )
            elif t == "INSERT":
                box = ezbbox.extents([e], fast=True)
                bb = (box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y) if box.has_data else None
                data.inserts.append(
                    InsertRec(
                        e.dxf.name,
                        _xy(e.dxf.insert),
                        float(e.dxf.get("rotation", 0)),
                        bb,
                        layer,
                        role,
                        handle,
                    )
                )
            elif t == "VIEWPORT" and paper:
                if int(e.dxf.get("id", 0)) == 1:
                    continue  # 배치 공간 전체 뷰
                frozen = [str(x) for x in (e.frozen_layers or [])]
                data.viewports.append(
                    ViewportRec(
                        center=_xy(e.dxf.center),
                        width=float(e.dxf.width),
                        height=float(e.dxf.height),
                        view_center=_xy(e.dxf.view_center_point),
                        view_height=float(e.dxf.view_height),
                        twist=float(e.dxf.get("view_twist_angle", 0) or 0),
                        frozen=frozen,
                        handle=handle,
                    )
                )
        except Exception as ex:  # 도형 하나가 이상해도 전체 해석은 계속
            log.debug("도형 %s(%s)를 읽지 못함: %s", t, handle, ex)
    return data


def _add_arc(data: SpaceData, e: DXFGraphic, layer: str, role: str | None, lt: str, handle: str) -> None:
    c, r = _xy(e.dxf.center), float(e.dxf.radius)
    a0, a1 = float(e.dxf.start_angle), float(e.dxf.end_angle)
    data.arcs.append(ArcRec(c, r, a0, a1, layer, role, handle))
    if role in ("wall", "partition"):
        pts = _arc_points(c, r, a0, a1)
        for p, q in zip(pts, pts[1:], strict=False):
            data.segments.append(Seg(p, q, layer, role, lt, handle, from_arc=True))
        data.curved_walls.append(handle)


def read_drawing(path: Path, layer_map: LayerMap) -> DrawingData:
    """DXF 하나를 읽어 모형 공간과 배치 공간(레이아웃마다)을 펼친다."""
    doc = read_dxf(path)
    model = read_space(doc.modelspace(), doc, layer_map, "Model")
    layouts = []
    for layout in doc.layouts:
        if layout.is_modelspace:
            continue
        layouts.append(read_space(layout, doc, layer_map, layout.name, paper=True))
    return DrawingData(model=model, layouts=layouts, source=Path(path))
