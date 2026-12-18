"""DXF 읽기: 모형·배치 공간 도형을 역할이 붙은 단순한 기록으로 펼친다 (블록은 풀어서)."""

from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ezdxf import bbox as ezbbox
from ezdxf import colors as ezcolors
from ezdxf import path as ezpath
from ezdxf import recover
from ezdxf.document import Drawing
from ezdxf.entities import DXFGraphic, Insert
from ezdxf.layouts import BaseLayout
from shapely.geometry import MultiPoint

from interior3d.plan_parser.layer_map import LayerMap

log = logging.getLogger(__name__)

Pt = tuple[float, float]
#: 곡선 벽을 근사할 때 최소 선분 수 (FR 비범위: 곡선 벽은 선분 8개 이상으로)
ARC_MIN_SEGMENTS = 8
MAX_BLOCK_DEPTH = 4


#: 블록 모양을 따로 계산하는 역할 (가구·붙박이·조명 등)
SHAPE_ROLES = ("furniture", "sanitary", "builtin", "aircon", "lighting", "door")


@dataclass
class Seg:
    a: Pt
    b: Pt
    layer: str
    role: str | None
    linetype: str
    handle: str
    from_arc: bool = False
    color: str | None = None
    in_block: bool = False
    lineweight: int = -1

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
    in_block: bool = False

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
    color: str | None = None
    linetype: str = "CONTINUOUS"
    in_block: bool = False
    hatch: bool = False
    #: 해치 무늬 선 간격 (각도 → 간격 mm). 바닥 무늬 타일 크기 추정용
    pattern: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class CircleRec:
    center: Pt
    radius: float
    layer: str
    role: str | None
    handle: str
    color: str | None = None
    in_block: bool = False


@dataclass
class InsertRec:
    name: str
    insert: Pt
    rotation: float
    bbox: tuple[float, float, float, float] | None
    layer: str
    role: str | None
    handle: str
    #: 최소 외접 사각형 (가구·조명 등 SHAPE_ROLES만)
    outline: list[Pt] | None = None
    #: round(원) | rect
    shape: str | None = None
    linetype: str = "CONTINUOUS"
    in_block: bool = False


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
        """종이 좌표 → 모형 좌표 (FR-6). 보기 중심은 화면 좌표계(DCS). 모형 = DCS를 -twist만큼 돌린 것
        (실제 도면 2의 회전 뷰포트 보기 중심으로 확인: twist 90°의 보기 중심 (25002, 182802) = 모형 (182802, -25002))."""
        dx = (p[0] - self.center[0]) / self.scale + self.view_center[0]
        dy = (p[1] - self.center[1]) / self.scale + self.view_center[1]
        a = math.radians(-self.twist)
        return (dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a))

    def to_paper(self, m: Pt) -> Pt:
        """모형 좌표 → 종이 좌표."""
        a = math.radians(self.twist)
        dx, dy = m[0] * math.cos(a) - m[1] * math.sin(a), m[0] * math.sin(a) + m[1] * math.cos(a)
        return (
            self.center[0] + (dx - self.view_center[0]) * self.scale,
            self.center[1] + (dy - self.view_center[1]) * self.scale,
        )

    def model_dir(self, paper_dir: Pt) -> Pt:
        """종이 위 방향 벡터 → 모형 방향 벡터."""
        a = math.radians(-self.twist)
        return (
            paper_dir[0] * math.cos(a) - paper_dir[1] * math.sin(a),
            paper_dir[0] * math.sin(a) + paper_dir[1] * math.cos(a),
        )

    @property
    def view_direction(self) -> float:
        """입면 짝짓기에서 보는 방향 (도, 0 = +X): 종이 위쪽이 모형에서 가리키는 방향."""
        return (90.0 - self.twist) % 360.0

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
    circles: list[CircleRec] = field(default_factory=list)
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


def _color(e: DXFGraphic, doc: Drawing, layer: str, parent: str | None) -> str | None:
    """도형 색 → '#RRGGBB'. BYLAYER는 레이어 색, BYBLOCK은 블록 참조 색."""
    try:
        tc = e.dxf.get("true_color")
        if tc is not None:
            r, g, b = ezcolors.int2rgb(tc)
            return f"#{r:02X}{g:02X}{b:02X}"
        aci = int(e.dxf.get("color", 256))
        if aci == 0:
            return parent
        if aci == 256:
            if layer not in doc.layers:
                return None
            ly = doc.layers.get(layer)
            if ly.dxf.get("true_color") is not None:
                r, g, b = ezcolors.int2rgb(ly.dxf.true_color)
                return f"#{r:02X}{g:02X}{b:02X}"
            aci = abs(int(ly.dxf.get("color", 7)))
        if aci in (7, 255) or not 1 <= aci <= 255:
            return "#FFFFFF" if aci == 7 else None
        r, g, b = ezcolors.aci2rgb(aci)
        return f"#{r:02X}{g:02X}{b:02X}"
    except Exception:
        return None


@dataclass
class _Ctx:
    layer: str
    linetype: str
    handle: str
    color: str | None
    in_block: bool


def _flatten(
    entities: Iterator[DXFGraphic],
    doc: Drawing,
    depth: int = 0,
    parent: _Ctx | None = None,
) -> Iterator[tuple[DXFGraphic, _Ctx]]:
    """(도형, 맥락). 블록 안 '0' 레이어 도형은 블록 참조의 레이어를 받고, 핸들은 블록 참조의 핸들."""
    for e in entities:
        layer = e.dxf.get("layer", "0")
        if parent is not None and layer == "0":
            layer = parent.layer
        lt = _linetype(e, doc, parent.linetype if parent else None)
        handle = parent.handle if parent else (e.dxf.get("handle") or "")
        ctx = _Ctx(
            layer, lt, handle, _color(e, doc, layer, parent.color if parent else None), parent is not None
        )
        if isinstance(e, Insert) and depth < MAX_BLOCK_DEPTH:
            yield e, ctx
            try:
                children = list(e.virtual_entities())
            except Exception as ex:  # 손상된 블록은 건너뜀
                log.debug("블록 %s를 풀지 못함: %s", e.dxf.get("name"), ex)
                continue
            yield from _flatten(iter(children), doc, depth + 1, _Ctx(layer, lt, handle, ctx.color, True))
        else:
            yield e, ctx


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
    for e, c in _flatten(iter(layout), doc):
        layer, lt, handle = c.layer, c.linetype, c.handle
        data.layer_counts[layer] += 1
        role = layer_map.role_of(layer)
        t = e.dxftype()
        try:
            if t == "LINE":
                data.segments.append(
                    Seg(
                        _xy(e.dxf.start),
                        _xy(e.dxf.end),
                        layer,
                        role,
                        lt,
                        handle,
                        color=c.color,
                        in_block=c.in_block,
                        lineweight=int(e.dxf.get("lineweight", -1)),
                    )
                )
            elif t in ("LWPOLYLINE", "POLYLINE"):
                closed = bool(e.closed) if t == "LWPOLYLINE" else bool(e.is_closed)
                if closed:
                    pts = [_xy(p) for p in ezpath.make_path(e).flattening(5)]
                    if len(pts) >= 4:
                        data.polys.append(
                            PolyRec(
                                pts[:-1] if pts[0] == pts[-1] else pts,
                                layer,
                                role,
                                handle,
                                color=c.color,
                                linetype=lt,
                                in_block=c.in_block,
                            )
                        )
                lw = int(e.dxf.get("lineweight", -1))
                if t == "LWPOLYLINE" and e.dxf.get("const_width", 0):
                    lw = max(lw, int(float(e.dxf.const_width) * 100))
                for sub in e.virtual_entities():
                    if sub.dxftype() == "LINE":
                        data.segments.append(
                            Seg(
                                _xy(sub.dxf.start),
                                _xy(sub.dxf.end),
                                layer,
                                role,
                                lt,
                                handle,
                                color=c.color,
                                in_block=c.in_block,
                                lineweight=lw,
                            )
                        )
                    elif sub.dxftype() == "ARC":
                        _add_arc(data, sub, layer, role, lt, handle, c.in_block)
            elif t == "ARC":
                _add_arc(data, e, layer, role, lt, handle, c.in_block)
            elif t == "CIRCLE":
                data.circles.append(
                    CircleRec(
                        _xy(e.dxf.center), float(e.dxf.radius), layer, role, handle, c.color, c.in_block
                    )
                )
            elif t in ("TEXT", "MTEXT", "ATTRIB"):
                text = e.plain_text() if t == "MTEXT" else e.dxf.get("text", "")
                text = text.strip()
                if text:
                    height = float(e.dxf.get("char_height" if t == "MTEXT" else "height", 0) or 0)
                    data.texts.append(TextRec(_xy(e.dxf.insert), text, layer, role, height, handle))
            elif t == "HATCH":
                solid = bool(e.dxf.get("solid_fill", 0))
                pattern = []
                if not solid and e.pattern is not None:
                    for pl in e.pattern.lines:
                        off = math.hypot(*pl.offset[:2])
                        if off > 0:
                            pattern.append((float(pl.angle) % 180.0, off))
                for p in ezpath.from_hatch(e):
                    pts = [_xy(v) for v in p.flattening(5)]
                    if len(pts) >= 4:
                        data.polys.append(
                            PolyRec(
                                pts[:-1] if pts[0] == pts[-1] else pts,
                                layer,
                                role,
                                handle,
                                solid=solid,
                                color=c.color,
                                in_block=c.in_block,
                                hatch=True,
                                pattern=pattern,
                            )
                        )
            elif t == "INSERT":
                box = ezbbox.extents([e], fast=True)
                bb = (box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y) if box.has_data else None
                rec = InsertRec(
                    e.dxf.name,
                    _xy(e.dxf.insert),
                    float(e.dxf.get("rotation", 0)),
                    bb,
                    layer,
                    role,
                    handle,
                    linetype=lt,
                    in_block=c.in_block,
                )
                if role in SHAPE_ROLES:
                    rec.outline, rec.shape = _block_shape(e)
                data.inserts.append(rec)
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


def _block_shape(ins: Insert) -> tuple[list[Pt] | None, str | None]:
    """블록 참조의 최소 외접 사각형과 모양(원이 대부분이면 round)."""
    pts: list[Pt] = []
    circle_r = 0.0
    try:
        for v in ins.virtual_entities():
            if v.dxftype() in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF", "HATCH", "POINT"):
                continue
            if v.dxftype() == "CIRCLE":
                circle_r = max(circle_r, float(v.dxf.radius))
            try:
                pts.extend(_xy(q) for q in ezpath.make_path(v).flattening(5))
            except Exception:
                continue
    except Exception:
        return None, None
    if len(pts) < 3:
        return None, None
    mrr = MultiPoint(pts).minimum_rotated_rectangle
    if mrr.geom_type != "Polygon":
        return None, None
    rect = [(float(x), float(y)) for x, y in list(mrr.exterior.coords)[:-1]]
    w = math.dist(rect[0], rect[1])
    h = math.dist(rect[1], rect[2])
    shape = "round" if circle_r > 0 and abs(2 * circle_r - max(w, h)) <= 0.1 * max(w, h) else "rect"
    return rect, shape


def _add_arc(
    data: SpaceData,
    e: DXFGraphic,
    layer: str,
    role: str | None,
    lt: str,
    handle: str,
    in_block: bool = False,
) -> None:
    c, r = _xy(e.dxf.center), float(e.dxf.radius)
    a0, a1 = float(e.dxf.start_angle), float(e.dxf.end_angle)
    data.arcs.append(ArcRec(c, r, a0, a1, layer, role, handle, in_block))
    if role in ("wall", "partition"):
        pts = _arc_points(c, r, a0, a1)
        for p, q in zip(pts, pts[1:], strict=False):
            data.segments.append(Seg(p, q, layer, role, lt, handle, from_arc=True, in_block=in_block))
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
