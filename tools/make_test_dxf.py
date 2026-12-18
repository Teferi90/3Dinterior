"""합성 테스트 도면 생성기 (docs/testing.md "합성 도면 케이스").

회사의 실제 작도 방식(도면 읽기 규칙 v0.5)을 흉내 낸다:
- 벽은 `wall`·`목공` 레이어의 **열린** 폴리라인(벽 양쪽 면), 문·창 자리에서 끊기고 끝에 짧은 마감선
- 문은 `F-DOOR`의 문짝 선 + 열림 호, 창은 `wid` 창틀 선
- 기둥은 `wall` 닫힌 사각형 + `AREA-HAT` 채움, 가벽 속은 `해치` 빗금
- 실 이름·면적은 배치 공간 `0` 레이어 문자, 시트는 `0.도면틀` 도면틀 + 아래 제목, 평면도 뷰포트

사용법::

    python tools/make_test_dxf.py            # testdata/synthetic/dxf/ 와 expected/ 를 다시 만든다
    python tools/make_test_dxf.py --out DIR  # 다른 폴더에

테스트는 `build_case(name, layer_names=...)`로 레이어 이름만 바꾼 도면도 만든다 (AT-15).
골든 파일(expected/*.json)은 해석기 결과가 아니라 이 생성기가 그린 도형에서 직접 계산한다.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf.document import Drawing
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "testdata" / "synthetic"

Pt = tuple[float, float]

#: 역할 → 실제 회사 도면 레이어 이름 (AT-15는 이것을 레이어 표 이름·대소문자 변형으로 바꿔 본다)
LAYERS: dict[str, str] = {
    "wall": "wall",
    "partition": "목공",
    "wall_hatch": "해치",
    "column_fill": "AREA-HAT",
    "window": "wid",
    "door": "F-DOOR",
    "text": "TEXT",
    "paper_text": "0",
    "frame": "0.도면틀",
    "dim": "DIM",
}


# ---------------------------------------------------------------- 좌표 도구


def rot(p: Pt, deg: float, origin: Pt = (0.0, 0.0)) -> Pt:
    """origin 기준 반시계 회전."""
    a = math.radians(deg)
    x, y = p[0] - origin[0], p[1] - origin[1]
    return (origin[0] + x * math.cos(a) - y * math.sin(a), origin[1] + x * math.sin(a) + y * math.cos(a))


@dataclass
class Transform:
    """모형 공간에 그릴 때 적용하는 회전 + 이동 (c10, c08)."""

    angle: float = 0.0
    dx: float = 0.0
    dy: float = 0.0

    def __call__(self, p: Pt) -> Pt:
        x, y = rot(p, self.angle)
        return (round(x + self.dx, 6), round(y + self.dy, 6))

    def poly(self, pts: Iterable[Pt]) -> list[Pt]:
        return [self(p) for p in pts]


@dataclass
class Viewport:
    """배치 공간 뷰포트 (종이 중심, 종이 크기, 모형 보기 중심, 모형 보기 높이)."""

    center: Pt
    width: float
    height: float
    view_center: Pt
    view_height: float
    twist: float = 0.0
    frozen: list[str] = field(default_factory=list)

    @property
    def scale(self) -> float:
        return self.height / self.view_height

    def to_paper(self, m: Pt) -> Pt:
        """모형 좌표 → 종이 좌표 (해석기의 역변환과 짝)."""
        d = rot(m, self.twist)  # 모형 = DCS를 -twist 돌린 것 (해석기와 짝)
        c = self.view_center
        return (self.center[0] + (d[0] - c[0]) * self.scale, self.center[1] + (d[1] - c[1]) * self.scale)


# ---------------------------------------------------------------- 고리 자르기 (벽 면을 열린 선으로)


def _ring_points(poly: Polygon) -> list[Pt]:
    pts = list(poly.exterior.coords)[:-1]
    return [(round(x, 6), round(y, 6)) for x, y in pts]


def _cut_ring(ring: list[Pt], cuts: list[tuple[Pt, Pt]]) -> list[list[Pt]]:
    """고리(닫힌 점 목록)에서 cuts(a→b, 고리 진행 방향)를 잘라 남은 열린 선 목록."""
    ls = LineString([*ring, ring[0]])
    total = ls.length
    intervals = []
    for a, b in cuts:
        pa, pb = ls.project(Point(a)), ls.project(Point(b))
        if pb < pa:  # 고리 시작점을 지나가는 구간
            intervals += [(pa, total), (0.0, pb)]
        else:
            intervals.append((pa, pb))
    intervals.sort()
    keep: list[tuple[float, float]] = []
    pos = 0.0
    for a, b in intervals:
        if a > pos + 1e-6:
            keep.append((pos, a))
        pos = max(pos, b)
    if pos < total - 1e-6:
        keep.append((pos, total))
    # 처음과 끝 구간이 고리 시작점에서 이어지면 하나로
    if len(keep) >= 2 and keep[0][0] < 1e-6 and keep[-1][1] > total - 1e-6:
        first = keep.pop(0)
        last = keep.pop()
        keep.append((last[0], total + first[1]))
    if not keep:
        return [[*ring, ring[0]]]
    runs = []
    vertex_d = [ls.project(Point(p)) for p in ring]
    for a, b in keep:
        pts = [ls.interpolate(a % total if a > total else a)]
        for k in range(2):  # 두 바퀴까지 (구간이 시작점을 넘는 경우)
            for d in vertex_d:
                dd = d + k * total
                if a + 1e-6 < dd < b - 1e-6:
                    pts.append(Point(ring[vertex_d.index(d)]))
        end = b - total if b > total else b
        pts.append(ls.interpolate(end))
        runs.append([(round(p.x, 6), round(p.y, 6)) for p in pts])
    return runs


# ---------------------------------------------------------------- 도면 만들기


@dataclass
class Opening:
    """벽 틈 하나. a, b는 실 안쪽 면 위의 두 점 (고리 진행 방향 순서)."""

    a: Pt
    b: Pt
    kind: str  # door | window | column | none
    hinge_at_a: bool = True
    swing_side: int = 1  # +1 = 실 안쪽(안쪽 고리의 왼쪽), -1 = 바깥
    double: bool = False


class Sheet:
    """배치 공간 시트 하나 (도면틀 + 제목 + 뷰포트)."""

    def __init__(
        self, title: str, origin: Pt, size: Pt = (42000, 29700), above_title: str | None = None
    ) -> None:
        self.title = title
        self.origin = origin
        self.size = size
        self.above_title = above_title
        self.viewports: list[Viewport] = []
        self.texts: list[tuple[Pt, str, float]] = []
        #: 배치 공간에 직접 그리는 것 (입면선, 도배마감 색 선, 범례, 조명 기호표). layout을 받는 함수
        self.draw: list[Callable[[Any], None]] = []


class Builder:
    """케이스 하나의 DXF와 골든 정보."""

    def __init__(self, layer_names: dict[str, str] | None = None) -> None:
        self.names = {**LAYERS, **(layer_names or {})}
        self.doc: Drawing = ezdxf.new("R2018", setup=True, units=4)  # 4 = mm
        self.doc.linetypes.add("HIDDEN", pattern=[9.525, 6.35, -3.175], description="Hidden __ __ __")
        for _role, name in self.names.items():
            if name not in self.doc.layers:
                self.doc.layers.add(name)
        self.msp = self.doc.modelspace()
        self.expected: dict[str, Any] = {"rooms": [], "openings": [], "columns": 0, "warnings": []}
        self.sheets: list[Sheet] = []
        self._wall_regions: list[Polygon] = []

    def layer(self, role: str) -> str:
        return self.names[role]

    def ensure_layer(self, name: str, color: int | None = None) -> str:
        """레이어가 없으면 만든다."""
        if name not in self.doc.layers:
            ly = self.doc.layers.add(name)
            if color is not None:
                ly.color = color
        return name

    # ---- 벽

    def walls_from_room(
        self,
        inner: Sequence[Pt],
        t: float,
        openings: Sequence[Opening] = (),
        tf: Transform | None = None,
        role: str = "wall",
    ) -> None:
        """안쪽 면 다각형(반시계) 둘레에 두께 t의 벽을 열린 선으로 그린다."""
        tf = tf or Transform()
        inner_poly = Polygon(inner)
        outer_poly = inner_poly.buffer(t, join_style="mitre")
        self._wall_regions.append(outer_poly.difference(inner_poly))
        inner_ring = _ring_points(inner_poly)
        outer_ring = _ring_points(outer_poly)
        if not Polygon(outer_ring).exterior.is_ccw:
            outer_ring.reverse()
        self._faces(inner_ring, outer_ring, t, openings, tf, role)

    def wall_strip(
        self,
        p0: Pt,
        p1: Pt,
        t: float,
        openings: Sequence[Opening] = (),
        tf: Transform | None = None,
        role: str = "partition",
    ) -> None:
        """p0→p1 선을 왼쪽 면으로 하는 두께 t의 가벽 (양 끝은 다른 벽에 붙음)."""
        tf = tf or Transform()
        ux, uy = p1[0] - p0[0], p1[1] - p0[1]
        n = math.hypot(ux, uy)
        nx, ny = -uy / n * t, ux / n * t  # 왼쪽
        left = [p0, p1]
        right = [(p0[0] + nx * -1, p0[1] + ny * -1), (p1[0] + nx * -1, p1[1] + ny * -1)]
        self._wall_regions.append(Polygon([*left, right[1], right[0]]))
        for face in (left, right):
            cuts = []
            for o in openings:
                a = LineString(face).interpolate(LineString(face).project(Point(o.a)))
                b = LineString(face).interpolate(LineString(face).project(Point(o.b)))
                cuts.append((a.coords[0], b.coords[0]))
            for run in _cut_open(face, cuts):
                self.msp.add_lwpolyline(tf.poly(run), dxfattribs={"layer": self.layer(role)})
        for o in openings:
            self._opening(
                o,
                face_dir=(ux / n, uy / n),
                inner_side=(nx / t, ny / t),
                t=t,
                tf=tf,
                role=role,
                left_face=True,
            )
        # 가벽 속 빗금
        hatch = self.msp.add_hatch(dxfattribs={"layer": self.layer("wall_hatch")})
        hatch.set_pattern_fill("ANSI31", scale=10)
        hatch.paths.add_polyline_path(tf.poly([*left, right[1], right[0]]), is_closed=True)

    def _faces(
        self,
        inner_ring: list[Pt],
        outer_ring: list[Pt],
        t: float,
        openings: Sequence[Opening],
        tf: Transform,
        role: str,
    ) -> None:
        inner_ls = LineString([*inner_ring, inner_ring[0]])
        cuts_in, cuts_out = [], []
        for o in openings:
            cuts_in.append((o.a, o.b))
            cuts_out.append((_offset_point(inner_ls, o.a, t), _offset_point(inner_ls, o.b, t)))
        for ring, cuts in ((inner_ring, cuts_in), (outer_ring, cuts_out)):
            for run in _cut_ring(ring, cuts):
                self.msp.add_lwpolyline(tf.poly(run), dxfattribs={"layer": self.layer(role)})
        for o in openings:
            d = inner_ls.project(Point(o.a))
            p = inner_ls.interpolate(d)
            q = inner_ls.interpolate(min(d + 1, inner_ls.length))
            ux, uy = q.x - p.x, q.y - p.y
            n = math.hypot(ux, uy)
            self._opening(
                o,
                face_dir=(ux / n, uy / n),
                inner_side=(-uy / n, ux / n),
                t=t,
                tf=tf,
                role=role,
                left_face=True,
            )

    def _opening(
        self,
        o: Opening,
        face_dir: Pt,
        inner_side: Pt,
        t: float,
        tf: Transform,
        role: str,
        left_face: bool,
    ) -> None:
        """틈 양 끝 마감선 + 문(호·문짝)·창(창틀 선). inner_side = 실 안쪽 방향 단위 벡터."""
        out = (-inner_side[0], -inner_side[1])
        if o.kind == "column":
            return
        for p in (o.a, o.b):  # 마감선 (벽 두께 방향)
            self.msp.add_line(
                tf(p), tf((p[0] + out[0] * t, p[1] + out[1] * t)), dxfattribs={"layer": self.layer(role)}
            )
        width = math.dist(o.a, o.b)
        center_face = ((o.a[0] + o.b[0]) / 2, (o.a[1] + o.b[1]) / 2)
        center = (center_face[0] + out[0] * t / 2, center_face[1] + out[1] * t / 2)
        angle = math.degrees(math.atan2(face_dir[1], face_dir[0])) % 180
        if o.kind == "door":
            side = inner_side if o.swing_side > 0 else out
            base_face = o.a if o.swing_side > 0 else (o.a[0] + out[0] * t, o.a[1] + out[1] * t)
            other_face = o.b if o.swing_side > 0 else (o.b[0] + out[0] * t, o.b[1] + out[1] * t)
            leaves = (
                [(base_face, other_face)]
                if not o.double
                else [(base_face, center_face), (other_face, center_face)]
            )
            if not o.double and not o.hinge_at_a:
                leaves = [(other_face, base_face)]
            for hinge, closed_end in leaves:
                r = math.dist(hinge, closed_end)
                open_end = (hinge[0] + side[0] * r, hinge[1] + side[1] * r)
                self.msp.add_lwpolyline(tf.poly([hinge, open_end]), dxfattribs={"layer": self.layer("door")})
                a0 = math.degrees(math.atan2(closed_end[1] - hinge[1], closed_end[0] - hinge[0]))
                a1 = math.degrees(math.atan2(open_end[1] - hinge[1], open_end[0] - hinge[0]))
                # 반시계로 90° 이하가 되도록 시작·끝 정렬
                if (a1 - a0) % 360 > 180:
                    a0, a1 = a1, a0
                self.msp.add_arc(
                    tf(hinge), r, a0 + tf.angle, a1 + tf.angle, dxfattribs={"layer": self.layer("door")}
                )
            if o.double:
                swing = "double"
            else:
                hinge = leaves[0][0]
                # 열리는 방향(side)을 보고 섰을 때 경첩이 왼쪽이면 left
                left_vec = (-side[1], side[0])
                rel = (hinge[0] - center_face[0], hinge[1] - center_face[1])
                swing = "left" if rel[0] * left_vec[0] + rel[1] * left_vec[1] > 0 else "right"
            self.expected["openings"].append(
                {
                    "type": "door",
                    "width": round(width, 3),
                    "swing": swing,
                    "center": [round(c, 3) for c in tf(center)],
                    "rotation": round((angle + tf.angle) % 180, 3),
                }
            )
        elif o.kind == "sliding":
            # 미닫이: 벽 두께 안의 평행한 문짝 선 2개 (열림 호 없음)
            for start, end, k in ((o.a, o.b, 0.35), (o.b, o.a, 0.65)):
                tip = (start[0] + (end[0] - start[0]) * 0.55, start[1] + (end[1] - start[1]) * 0.55)
                off = (out[0] * t * k, out[1] * t * k)
                self.msp.add_lwpolyline(
                    tf.poly([(start[0] + off[0], start[1] + off[1]), (tip[0] + off[0], tip[1] + off[1])]),
                    dxfattribs={"layer": self.layer("door")},
                )
            self.expected["openings"].append(
                {
                    "type": "door",
                    "width": round(width, 3),
                    "swing": "sliding",
                    "center": [round(c, 3) for c in tf(center)],
                    "rotation": round((angle + tf.angle) % 180, 3),
                }
            )
        elif o.kind == "window":
            for k in (0.3, 0.5, 0.7):  # 창틀·유리 선 3줄
                off = (out[0] * t * k, out[1] * t * k)
                self.msp.add_lwpolyline(
                    tf.poly([(o.a[0] + off[0], o.a[1] + off[1]), (o.b[0] + off[0], o.b[1] + off[1])]),
                    dxfattribs={"layer": self.layer("window")},
                )
            self.expected["openings"].append(
                {
                    "type": "window",
                    "width": round(width, 3),
                    "center": [round(c, 3) for c in tf(center)],
                    "rotation": round((angle + tf.angle) % 180, 3),
                }
            )

    def column(self, x0: float, y0: float, x1: float, y1: float, tf: Transform | None = None) -> None:
        """채워진 기둥 (닫힌 사각형 + 회색 채움)."""
        tf = tf or Transform()
        pts = tf.poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        self.msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": self.layer("wall")})
        hatch = self.msp.add_hatch(color=8, dxfattribs={"layer": self.layer("column_fill")})
        hatch.paths.add_polyline_path(pts, is_closed=True)
        self._wall_regions.append(box(x0, y0, x1, y1))
        self.expected["columns"] += 1

    def hidden_partition(self, p0: Pt, p1: Pt, t: float, tf: Transform | None = None) -> None:
        """가벽 레이어의 숨은선 한 쌍 (3D에 세우지 않음, PLAN-003)."""
        tf = tf or Transform()
        ux, uy = p1[0] - p0[0], p1[1] - p0[1]
        n = math.hypot(ux, uy)
        off = (uy / n * t, -ux / n * t)
        for a, b in ((p0, p1), ((p0[0] + off[0], p0[1] + off[1]), (p1[0] + off[0], p1[1] + off[1]))):
            self.msp.add_line(
                tf(a), tf(b), dxfattribs={"layer": self.layer("partition"), "linetype": "HIDDEN"}
            )
        self.expected["warnings"].append("PLAN-003")

    def finish_rooms(
        self, rooms: Sequence[tuple[str | None, Sequence[Pt]]], tf: Transform | None = None
    ) -> None:
        """골든 정보: 실 이름·면적, 벽 영역 합."""
        tf = tf or Transform()
        walls = unary_union(self._wall_regions)
        self.expected.setdefault("wall_regions", [])
        for g in getattr(walls, "geoms", [walls]):
            self.expected["wall_regions"].append(
                {
                    "exterior": [list(tf(p)) for p in _ring_points(g)],
                    "holes": [[list(tf(p)) for p in list(r.coords)[:-1]] for r in g.interiors],
                }
            )
        for name, pts in rooms:
            poly = Polygon(pts).difference(walls)
            self.expected["rooms"].append(
                {
                    "name": name,
                    "area": round(poly.area, 3),
                    "inside": [round(c, 3) for c in tf(_inside(poly))],
                }
            )
        self._wall_regions = []

    # ---- 문자·시트

    def model_text(self, p: Pt, text: str, height: float = 250, tf: Transform | None = None) -> None:
        """모형 공간 문자 (TEXT 레이어)."""
        tf = tf or Transform()
        self.msp.add_text(text, height=height, dxfattribs={"layer": self.layer("text"), "insert": tf(p)})

    def add_sheet(self, sheet: Sheet) -> Sheet:
        self.sheets.append(sheet)
        return sheet

    def _write_sheets(self) -> None:
        if not self.sheets:
            return
        layout = self.doc.layouts.new("배치1")
        frame_block = self.doc.blocks.new("도면틀 세로")
        frame_block.add_lwpolyline([(0, 0), (42000, 0), (42000, 29700), (0, 29700)], close=True)
        frame_block.add_lwpolyline([(500, 500), (41500, 500), (41500, 29200), (500, 29200)], close=True)
        for sheet in self.sheets:
            ox, oy = sheet.origin
            layout.add_blockref("도면틀 세로", (ox, oy), dxfattribs={"layer": self.layer("frame")})
            layout.add_text(
                sheet.title,
                height=500,
                dxfattribs={"layer": self.layer("paper_text"), "insert": (ox + 1000, oy + 1000)},
            )
            if sheet.above_title:
                layout.add_text(
                    sheet.above_title,
                    height=800,
                    dxfattribs={"layer": "FUR", "insert": (ox + 1000, oy + sheet.size[1] + 400)},
                )
            for vp in sheet.viewports:
                v = layout.add_viewport(
                    center=vp.center,
                    size=(vp.width, vp.height),
                    view_center_point=vp.view_center,
                    view_height=vp.view_height,
                )
                v.dxf.view_twist_angle = vp.twist
                v.dxf.status = 2
                if vp.frozen:
                    v.frozen_layers = vp.frozen
            for p, text, h in sheet.texts:
                layout.add_text(text, height=h, dxfattribs={"layer": self.layer("paper_text"), "insert": p})
            for fn in sheet.draw:
                fn(layout)

    def save(self, path: Path) -> None:
        self._write_sheets()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.saveas(path)


def _offset_point(ls: LineString, p: Pt, t: float) -> Pt:
    """안쪽 고리 위 점 p를 바깥(오른쪽)으로 t만큼 옮긴 점."""
    d = ls.project(Point(p))
    a = ls.interpolate(max(d - 0.5, 0))
    b = ls.interpolate(min(d + 0.5, ls.length))
    ux, uy = b.x - a.x, b.y - a.y
    n = math.hypot(ux, uy)
    return (round(p[0] + uy / n * t, 6), round(p[1] - ux / n * t, 6))


def _cut_open(face: list[Pt], cuts: list[tuple[Pt, Pt]]) -> list[list[Pt]]:
    ls = LineString(face)
    intervals = sorted(tuple(sorted((ls.project(Point(a)), ls.project(Point(b))))) for a, b in cuts)
    runs, pos = [], 0.0
    for a, b in intervals:
        if a > pos + 1e-6:
            runs.append((pos, a))
        pos = max(pos, b)
    if pos < ls.length - 1e-6:
        runs.append((pos, ls.length))
    return [[ls.interpolate(a).coords[0], ls.interpolate(b).coords[0]] for a, b in runs]


def _inside(poly: Any) -> Pt:
    p = poly.representative_point()
    return (p.x, p.y)


def _plan_sheet(
    b: Builder, model_box: tuple[float, float, float, float], title: str = "평면도", origin: Pt = (0, 0)
) -> Viewport:
    """평면도 시트 하나 + 모형 영역을 보여 주는 뷰포트 (축척 1:1)."""
    x0, y0, x1, y1 = model_box
    for name in ("ac", "c-door", "c라인", "tile", "전기", "조명", "FUR"):
        if name not in b.doc.layers:
            b.doc.layers.add(name)
    sheet = b.add_sheet(Sheet(title, origin))
    w, h = x1 - x0, y1 - y0
    vp = Viewport(
        center=(origin[0] + 21000, origin[1] + 15500),
        width=w,
        height=h,
        view_center=((x0 + x1) / 2, (y0 + y1) / 2),
        view_height=h,
        frozen=["ac", "c-door", "c라인", "tile", "전기", "조명"],
    )
    sheet.viewports.append(vp)
    return vp


def _room_label(b: Builder, vp: Viewport, model_p: Pt, name: str, area_m2: float | None = None) -> None:
    sheet = b.sheets[-1]
    p = vp.to_paper(model_p)
    sheet.texts.append((p, name, 300))
    if area_m2 is not None:
        sheet.texts.append(((p[0], p[1] - 450), f"{area_m2:.2f}㎡ / {area_m2 / 3.3058:.2f}py", 200))


# ---------------------------------------------------------------- 케이스


def _c01_geometry(b: Builder, tf: Transform) -> None:
    inner = [(0, 0), (4000, 0), (4000, 3000), (0, 3000)]
    b.walls_from_room(
        inner,
        150,
        [
            Opening((550, 0), (1450, 0), "door", hinge_at_a=True, swing_side=1),
            Opening((2900, 3000), (1100, 3000), "window"),
        ],
        tf=tf,
    )
    b.finish_rooms([("방", inner)], tf=tf)


def case_c01(layer_names: dict[str, str] | None = None) -> Builder:
    """4×3m 방, 열린 선 벽 150, 여닫이문 1, 창 1, 평면도 시트 1장."""
    b = Builder(layer_names)
    tf = Transform()
    _c01_geometry(b, tf)
    vp = _plan_sheet(b, (-1500, -1500, 5500, 4500))
    _room_label(b, vp, (2000, 1500), "방", 12.0)
    return b


def _c02_geometry(
    b: Builder, tf: Transform, hidden: bool = True, part_x: float = 3000
) -> list[tuple[Pt, str]]:
    inner = [(0, 0), (6100, 0), (6100, 3000), (0, 3000)]
    b.walls_from_room(
        inner,
        150,
        [
            Opening((600, 0), (1500, 0), "door", hinge_at_a=True, swing_side=1),
            Opening((5300, 3000), (3900, 3000), "window"),
        ],
        tf=tf,
    )
    # 가벽 (목공, 두께 100): x=3000~3100, 문 1 (y 1000~1900, 왼쪽 방으로 열림)
    b.wall_strip(
        (part_x, 0),
        (part_x, 3000),
        100,
        [Opening((part_x, 1000), (part_x, 1900), "door", hinge_at_a=False, swing_side=1)],
        tf=tf,
        role="partition",
    )
    if hidden:
        b.hidden_partition((4500, 600), (4500, 2400), 100, tf=tf)
    b.finish_rooms(
        [
            ("회의실", [(0, 0), (part_x, 0), (part_x, 3000), (0, 3000)]),
            ("사무실", [(part_x + 100, 0), (6100, 0), (6100, 3000), (part_x + 100, 3000)]),
        ],
        tf=tf,
    )
    return [((1500, 1500), "회의실"), ((4500, 1500), "사무실")]


def case_c02_reparse(layer_names: dict[str, str] | None = None, part_x: float = 3000) -> Builder:
    """AT-16 다시 해석용: c02 + 책장(FUR 선 + 이름·치수 문자). part_x로 가벽 위치를 옮긴 도면을 만든다."""
    b = Builder(layer_names)
    labels = _c02_geometry(b, Transform(), hidden=False, part_x=part_x)
    fur = b.ensure_layer("FUR")
    x0, y0, x1, y1 = 300, 2600, 1500, 2985
    for a, c in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        b.msp.add_line(a, c, dxfattribs={"layer": fur})
    b.model_text((300, 2300), "책장", 150)
    b.model_text((300, 2100), "1200*385*2000", 120)
    vp = _plan_sheet(b, (-1500, -1500, 7600, 4500))
    for p, name in labels:
        _room_label(b, vp, p, name, 9.0)
    return b


def case_c02(layer_names: dict[str, str] | None = None) -> Builder:
    """방 2개(이름은 배치 공간 문자), 가벽(목공), 가벽 숨은선 1, 문 2."""
    b = Builder(layer_names)
    tf = Transform()
    labels = _c02_geometry(b, tf)
    vp = _plan_sheet(b, (-1500, -1500, 7600, 4500))
    for p, name in labels:
        _room_label(b, vp, tf(p), name, 9.0)
    return b


def case_c03(layer_names: dict[str, str] | None = None) -> Builder:
    """L자 실 + 600×600 기둥 2 (벽선은 기둥에서 끊김)."""
    b = Builder(layer_names)
    inner = [(0, 0), (5000, 0), (5000, 2500), (2500, 2500), (2500, 4000), (0, 4000)]
    b.walls_from_room(
        inner,
        150,
        [
            Opening((0, 450), (450, 0), "column"),  # 왼쪽 아래 모서리 기둥 (고리 진행: 왼쪽 면 → 아래 면)
            Opening((2200, 0), (2800, 0), "column"),
            Opening((3500, 2500), (3000, 2500), "door", hinge_at_a=True, swing_side=1),
            Opening((0, 3500), (0, 1500), "window"),
        ],
    )
    b.column(-150, -150, 450, 450)
    b.column(2200, -150, 2800, 450)
    b._wall_regions.append(Polygon([(0, 0), (450, 0), (450, 450), (0, 450)]))
    b.finish_rooms([("거실", inner)])
    vp = _plan_sheet(b, (-1500, -1500, 6500, 5500))
    _room_label(b, vp, (1200, 1500), "거실")
    return b


def case_c08(layer_names: dict[str, str] | None = None) -> Builder:
    """모형 공간에 평면 3벌 (실측 c01 / 최종 c02 / 이전 안 c01 변형), 평면도 뷰포트는 두 번째."""
    b = Builder(layer_names)
    first = Transform(dx=0)
    _c01_geometry(b, first)
    second = Transform(dx=12000)
    labels = _c02_geometry(b, second, hidden=False)
    third = Transform(dx=24000)
    inner = [(0, 0), (5000, 0), (5000, 3500), (0, 3500)]
    b.walls_from_room(inner, 150, [Opening((800, 0), (1700, 0), "door")], tf=third)
    b.finish_rooms([("이전안", inner)], tf=third)
    vp = _plan_sheet(b, (10500, -1500, 19600, 4500))
    for p, name in labels:
        _room_label(b, vp, second(p), name)
    b.expected["selected_candidate"] = 2
    b.expected["candidates"] = 3
    return b


def case_c09(layer_names: dict[str, str] | None = None) -> Builder:
    """배치 공간 없음 (c01 평면 + 작은 실측 평면). 이름은 모형 공간 문자."""
    b = Builder(layer_names)
    _c01_geometry(b, Transform())
    small = Transform(dx=9000)
    inner = [(0, 0), (2000, 0), (2000, 1500), (0, 1500)]
    b.walls_from_room(inner, 150, [], tf=small)
    b.finish_rooms([(None, inner)], tf=small)
    b.model_text((1500, 1200), "방")
    b.expected["selected_candidate"] = 1
    b.expected["candidates"] = 2
    b.expected["warnings"].append("PLAN-080")
    return b


def case_c10(layer_names: dict[str, str] | None = None) -> Builder:
    """c02 전체를 30도 회전·이동 (축에 맞지 않은 도면)."""
    b = Builder(layer_names)
    tf = Transform(angle=30, dx=50000, dy=20000)
    labels = _c02_geometry(b, tf)
    hull = [tf(p) for p in [(-1500, -1500), (7600, -1500), (7600, 4500), (-1500, 4500)]]
    xs, ys = [p[0] for p in hull], [p[1] for p in hull]
    vp = _plan_sheet(b, (min(xs), min(ys), max(xs), max(ys)))
    for p, name in labels:
        _room_label(b, vp, tf(p), name, 9.0)
    return b


def case_c12(layer_names: dict[str, str] | None = None) -> Builder:
    """c02 + 치수·전기·설비·대응표 밖 레이어 다수 (무시해야 함)."""
    b = case_c02(layer_names)
    msp = b.msp
    for name in ("DIM", "전기", "설비", "가구배치안-old"):
        if name not in b.doc.layers:
            b.doc.layers.add(name)
    msp.add_linear_dim(base=(0, -800), p1=(0, -150), p2=(6250, -150), dxfattribs={"layer": "DIM"}).render()
    for i in range(12):
        msp.add_circle((300 + i * 450, 2700), 60, dxfattribs={"layer": "전기"})
        msp.add_line((300 + i * 450, 2640), (300 + i * 450, 2500), dxfattribs={"layer": "설비"})
    for i in range(120):  # 대응표에 없는 레이어에 도형 100개 이상 → PLAN-091
        msp.add_line((200 + i * 20, 200), (200 + i * 20, 400), dxfattribs={"layer": "가구배치안-old"})
    b.expected["warnings"].append("PLAN-091")
    return b


# ---------------------------------------------------------------- 2주차 케이스 도구

#: 입면 표시 → 보는 방향(도, 0 = +X). 뷰포트 회전(twist) = 90 - 방향 (보는 방향이 종이 위쪽)
FACE_DIRS = {"A": 90.0, "B": 0.0, "C": 270.0, "D": 180.0}
ELEV_LAYER = "입면선"


def _box_room(
    b: Builder, w: float, h: float, openings: Sequence[Opening] = (), name: str | None = "방", t: float = 150
) -> list[Pt]:
    inner = [(0, 0), (w, 0), (w, h), (0, h)]
    b.walls_from_room(inner, t, openings)
    return inner


def _face_points(box4: tuple[float, float, float, float], face: str, t: float) -> tuple[Pt, Pt, Pt]:
    """입면이 보는 벽면의 (왼쪽 끝, 오른쪽 끝, 벽 중심선 가운데 점). 실 안에서 그 벽을 바라본 기준."""
    x0, y0, x1, y1 = box4
    if face == "A":
        return (x0, y1), (x1, y1), ((x0 + x1) / 2, y1 + t / 2)
    if face == "B":
        return (x1, y1), (x1, y0), (x1 + t / 2, (y0 + y1) / 2)
    if face == "C":
        return (x1, y0), (x0, y0), ((x0 + x1) / 2, y0 - t / 2)
    return (x0, y0), (x0, y1), (x0 - t / 2, (y0 + y1) / 2)


def _elevation_sheet(
    b: Builder,
    origin: Pt,
    box4: tuple[float, float, float, float],
    ceiling: float,
    items: dict[str, list[tuple[Pt, Pt, float, float]]] | None = None,
    faces: Sequence[str] = ("A", "B", "C", "D"),
    title: str = "입면도",
    above_title: str | None = None,
    with_viewport: bool = True,
    t: float = 150,
) -> list[dict[str, Any]]:
    """입면 시트: 입면마다 실 외곽 사각형(높이 = 천장고) + 문·창 사각형, 아래에 그 벽 방향으로 돌린 평면 뷰포트.

    items[face] = [(평면 점 a, 평면 점 b, 아랫면, 윗면)] → 입면 안 세로 사각형.
    """
    b.ensure_layer(ELEV_LAYER)
    b.ensure_layer("FUR")
    sheet = b.add_sheet(Sheet(title, origin, above_title=above_title))
    x0, y0, x1, y1 = box4
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    golden = []
    for i, face in enumerate(faces):
        direction = FACE_DIRS[face]
        twist = (90.0 - direction) % 360.0
        rotated = twist in (90.0, 270.0)
        w = (y1 - y0 if rotated else x1 - x0) + 1200
        h = (x1 - x0 if rotated else y1 - y0) + 1200
        vc = rot((cx, cy), twist)
        vp = Viewport(
            center=(origin[0] + 3000 + i * 9500 + w / 2, origin[1] + 2500 + h / 2),
            width=w,
            height=h,
            view_center=vc,
            view_height=h,
            twist=twist,
        )
        if with_viewport:
            sheet.viewports.append(vp)
        a, bb, mid = _face_points(box4, face, t)
        ex0, ex1 = sorted((vp.to_paper(a)[0], vp.to_paper(bb)[0]))
        base = vp.center[1] + h / 2 + 1500
        rects = [((ex0, base), (ex1, base + ceiling))]
        for pa, pb, bottom, top in (items or {}).get(face, []):
            qa, qb = sorted((vp.to_paper(pa)[0], vp.to_paper(pb)[0]))
            rects.append(((qa, base + bottom), (qb, base + top)))

        def draw(
            layout: Any, rects: list = rects, letter: str = face, ex0: float = ex0, base: float = base
        ) -> None:
            for (u0, v0), (u1, v1) in rects:
                layout.add_lwpolyline(
                    [(u0, v0), (u1, v0), (u1, v1), (u0, v1)], close=True, dxfattribs={"layer": ELEV_LAYER}
                )
            layout.add_text(
                letter, height=350, dxfattribs={"layer": "0", "insert": (ex0, base + ceiling + 300)}
            )

        sheet.draw.append(draw)
        golden.append({"face": face, "view_direction": direction, "wall_point": [round(c, 3) for c in mid]})
    return golden


def _furniture_block(
    b: Builder, name: str, w: float, d: float, circle_r: float = 0.0, back: bool = False
) -> str:
    """원점 = 가운데인 가구·조명 블록 (블록 안 도형은 0 레이어 → 참조 레이어를 따름)."""
    if name in b.doc.blocks:
        return name
    blk = b.doc.blocks.new(name)
    if circle_r > 0 and abs(2 * circle_r - max(w, d)) < 1:
        blk.add_circle((0, 0), circle_r)
        return name
    blk.add_lwpolyline([(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)], close=True)
    if circle_r > 0:
        blk.add_circle((0, 0), circle_r)
    if back:
        blk.add_line((-w / 2, d / 2 - 60), (w / 2, d / 2 - 60))
    return name


def _rect(x0: float, y0: float, x1: float, y1: float) -> list[Pt]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _center(r: Sequence[Pt]) -> list[float]:
    xs, ys = [p[0] for p in r], [p[1] for p in r]
    return [round((min(xs) + max(xs)) / 2, 3), round((min(ys) + max(ys)) / 2, 3)]


# ---------------------------------------------------------------- 2주차 케이스


def case_c04(layer_names: dict[str, str] | None = None) -> Builder:
    """c01 + 입면 시트 1장 (벽 4면, 회전 뷰포트 0/90/180/270°, 천장 2,350, 창대 400, 문 높이 2,050)."""
    b = case_c01(layer_names)
    items = {
        "A": [((2900, 3000), (1100, 3000), 400, 2100)],  # 창 (위쪽 벽)
        "C": [((550, 0), (1450, 0), 0, 2050)],  # 문 (아래쪽 벽)
    }
    b.expected["elevations"] = _elevation_sheet(
        b, (0, -40000), (0, 0, 4000, 3000), 2350, items, title="입면도 방"
    )
    b.expected["ceiling_height"] = 2350
    b.expected["window"] = {"sill_height": 400, "head_height": 2100}
    b.expected["door"] = {"sill_height": 0, "head_height": 2050}
    return b


def case_c05(layer_names: dict[str, str] | None = None) -> Builder:
    """c02 + 입면 없음 + 평면도 시트의 `ch: 2440` 문자."""
    b = case_c02(layer_names)
    sheet = b.sheets[-1]
    vp = sheet.viewports[0]
    sheet.texts.append((vp.to_paper((3050, -1000)), "ch: 2440", 250))
    b.expected["ceiling_height"] = 2440
    b.expected["warnings"].append("PLAN-040")
    return b


def case_c06(layer_names: dict[str, str] | None = None) -> Builder:
    """양개문 1 (호 2개), 미닫이 1 (호 없이 문짝 선만)."""
    b = Builder(layer_names)
    inner = _box_room(
        b,
        5000,
        3000,
        [
            Opening((1000, 0), (2600, 0), "door", swing_side=1, double=True),
            Opening((5000, 1000), (5000, 1900), "sliding"),
        ],
    )
    b.finish_rooms([("방", inner)])
    vp = _plan_sheet(b, (-1500, -1500, 6500, 4500))
    _room_label(b, vp, (2500, 1500), "방")
    b.expected["warnings"].append("PLAN-012")
    return b


def case_c07(layer_names: dict[str, str] | None = None) -> Builder:
    """가구: 선으로 그린 책장 + `책장`·`2370*285*2000` 문자, 의자 블록 4, 문자 없는 상자 1, 4way 에어컨 1."""
    b = Builder(layer_names)
    inner = _box_room(b, 6000, 4000, [Opening((600, 0), (1500, 0), "door", swing_side=1)])
    b.finish_rooms([("사무실", inner)])
    fur, furb, ac = b.ensure_layer("FUR"), b.ensure_layer("Fur_B"), b.ensure_layer("ac")
    # 책장: FUR 레이어 선 4개 + 선반 선 (대각선 없음 → 이동 가구)
    x0, y0, x1, y1 = 1000, 3715, 3370, 4000
    for a, c in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        b.msp.add_line(a, c, dxfattribs={"layer": fur})
    for x in (1800, 2600):
        b.msp.add_line((x, y0), (x, y1), dxfattribs={"layer": fur})
    b.model_text((1000, 3400), "책장", 200)
    b.model_text((1000, 3150), "2370*285*2000", 150)
    chair = _furniture_block(b, "CHAIR-A1", 450, 450, back=True)
    chairs = [((4000, 1500), 0), ((4800, 1500), 0), ((4000, 2600), 180), ((4800, 2600), 180)]
    for p, r in chairs:
        b.msp.add_blockref(chair, p, dxfattribs={"layer": furb, "rotation": r})
    box_r = _rect(1000, 1000, 1800, 1600)
    b.msp.add_lwpolyline(box_r, close=True, dxfattribs={"layer": furb})
    acb = _furniture_block(b, "AC-4WAY", 950, 950, circle_r=300)
    b.msp.add_blockref(acb, (3000, 2000), dxfattribs={"layer": ac})
    vp = _plan_sheet(b, (-1500, -1500, 7500, 5500))
    _room_label(b, vp, (5200, 3400), "사무실")
    b.expected["furniture"] = {
        "count": 7,
        "bookshelf": {"label": "책장", "size": [2370, 285, 2000], "center": _center(_rect(x0, y0, x1, y1))},
        "chairs": [list(p) for p, _ in chairs],
        "box": {"center": _center(box_r), "size": [800, 600]},
        "aircon": {"label": "에어컨 4way", "center": [3000, 2000], "mount": "ceiling"},
    }
    b.expected["warnings"].append("PLAN-052")
    return b


def case_c11(layer_names: dict[str, str] | None = None) -> Builder:
    """짝 없는 벽 선, 벽 밖의 문 호, 이름 없는 실, 뷰포트 없는 입면 → PLAN-001, 010, 020, 042."""
    b = Builder(layer_names)
    inner = _box_room(b, 4000, 3000)
    b.finish_rooms([(None, inner)])
    b.msp.add_line((1000, 1500), (2500, 1500), dxfattribs={"layer": b.layer("wall")})
    b.msp.add_arc((2000, 600), 800, 0, 90, dxfattribs={"layer": b.layer("door")})
    b.msp.add_lwpolyline([(2000, 600), (2000, 1400)], dxfattribs={"layer": b.layer("door")})
    _plan_sheet(b, (-1500, -1500, 5500, 4500))
    _elevation_sheet(b, (0, -40000), (0, 0, 4000, 3000), 2400, faces=("A",), with_viewport=False)
    b.expected["warnings"] = ["PLAN-001", "PLAN-010", "PLAN-020", "PLAN-042"]
    return b


def case_c13(layer_names: dict[str, str] | None = None) -> Builder:
    """주방: FUR 외곽 + 한 줄 대각선 / X / 숨은선 외곽 / `신발장` 문자 + X / 기호 없는 외곽,
    Fur_B 숨은선 침대 + `침대`, 가전 `*셰프컬렉션 w595*h1927*d590`."""
    b = Builder(layer_names)
    inner = _box_room(b, 5000, 4000, [Opening((600, 0), (1500, 0), "door", swing_side=1)])
    b.finish_rooms([("주방", inner)])
    fur, furb = b.ensure_layer("FUR"), b.ensure_layer("Fur_B")

    def outline(r: list[Pt], layer: str, hidden: bool = False) -> None:
        attrs = {"layer": layer, **({"linetype": "HIDDEN"} if hidden else {})}
        b.msp.add_lwpolyline(r, close=True, dxfattribs=attrs)

    def diag(r: list[Pt], cross: bool) -> None:
        b.msp.add_line(r[0], r[2], dxfattribs={"layer": fur})
        if cross:
            b.msp.add_line(r[1], r[3], dxfattribs={"layer": fur})

    b1, b2, b3, b4 = (
        _rect(100, 3300, 1000, 3900),
        _rect(1200, 3300, 3000, 3900),
        _rect(3200, 3500, 4900, 3900),
        _rect(4300, 100, 4900, 1000),
    )
    outline(b1, fur)
    diag(b1, False)
    outline(b2, fur)
    diag(b2, True)
    outline(b3, fur, hidden=True)
    outline(b4, fur)
    diag(b4, True)
    b.model_text((3900, 600), "신발장", 150)
    plain = _rect(3200, 2000, 4900, 2800)
    outline(plain, fur)
    bed = _rect(300, 600, 1800, 2600)
    outline(bed, furb, hidden=True)
    b.model_text((900, 1500), "침대", 200)
    fridge = _rect(2200, 1500, 2795, 2090)
    outline(fridge, furb)
    b.model_text((2250, 1350), "*셰프컬렉션 w595*h1927*d590", 100)
    vp = _plan_sheet(b, (-1500, -1500, 6500, 5500))
    _room_label(b, vp, (2500, 2900), "주방")
    b.expected["builtins"] = [
        {"center": _center(b1), "kind": "tall_cabinet", "symbol": "single_diagonal", "bottom": 0},
        {"center": _center(b2), "kind": "base_cabinet", "symbol": "cross", "bottom": 0},
        {"center": _center(b3), "kind": "wall_cabinet", "symbol": "hidden_outline", "bottom": 1450},
        {"center": _center(b4), "kind": "tall_cabinet", "symbol": "cross", "bottom": 0, "label": "신발장"},
    ]
    b.expected["furniture"] = {
        "plain": {"center": _center(plain)},
        "bed": {"center": _center(bed), "label": "침대"},
        "fridge": {"center": _center(fridge), "label": "셰프컬렉션", "size": [595, 590, 1927]},
    }
    return b


def _three_rooms(b: Builder, names: Sequence[str]) -> list[tuple[Pt, str]]:
    """가로로 늘어선 실 3개 (바깥 벽 150, 가벽 100)."""
    inner = [(0, 0), (9200, 0), (9200, 3000), (0, 3000)]
    b.walls_from_room(inner, 150, [Opening((600, 0), (1500, 0), "door", swing_side=1)])
    b.wall_strip((3000, 0), (3000, 3000), 100, role="partition")
    b.wall_strip((6100, 0), (6100, 3000), 100, role="partition")
    rooms = [_rect(0, 0, 3000, 3000), _rect(3100, 0, 6100, 3000), _rect(6200, 0, 9200, 3000)]
    b.finish_rooms(list(zip(names, rooms, strict=True)))
    return [((1500, 1500), names[0]), ((4600, 1500), names[1]), ((7700, 1500), names[2])]


def case_c14(layer_names: dict[str, str] | None = None) -> Builder:
    """실 3개: 300×600 줄눈 전체 / 일부(600×600) / 없음. tile은 패턴도 시트에서만 켬."""
    b = Builder(layer_names)
    labels = _three_rooms(b, ("화장실", "주방", "방"))
    tile = b.ensure_layer("tile")

    def grid(x0: float, y0: float, x1: float, y1: float, sx: float, sy: float) -> None:
        x = x0
        while x <= x1 + 1e-6:
            b.msp.add_line((x, y0), (x, y1), dxfattribs={"layer": tile})
            x += sx
        y = y0
        while y <= y1 + 1e-6:
            b.msp.add_line((x0, y), (x1, y), dxfattribs={"layer": tile})
            y += sy

    grid(0, 0, 3000, 3000, 300, 600)
    grid(3100, 0, 4300, 1800, 600, 600)
    box4 = (-1500, -1500, 10700, 4500)
    vp = _plan_sheet(b, box4)
    for p, name in labels:
        _room_label(b, vp, p, name)
    pattern = b.add_sheet(Sheet("평면도", (0, -40000), above_title="패턴도"))
    pattern.viewports.append(
        Viewport(
            center=(21000, -40000 + 15500),
            width=vp.width,
            height=vp.height,
            view_center=vp.view_center,
            view_height=vp.view_height,
            frozen=["ac", "c-door", "c라인", "전기", "조명"],
        )
    )
    b.expected["floor"] = [
        {"name": "화장실", "label": "타일", "tile_mm": [300, 600]},
        {"name": "주방", "label": "부분 타일", "tile_mm": [600, 600]},
        {"name": "방", "label": None},
    ]
    b.expected["warnings"].append("PLAN-070")
    return b


#: 도배마감 범례 (ACI 색 번호, 제품 문자)
WALLPAPER_LEGEND = [
    (30, "LG 8197-01", "#FF7F00"),
    (3, "개나리 99128-5", "#00FF00"),
    (5, "현대 7045-5", "#0000FF"),
]


def case_c15(layer_names: dict[str, str] | None = None) -> Builder:
    """도배마감 시트: 범례 3색, `82` 색 선 4개, `AREA-HAT` 색 채움 1개, 범례에 없는 색 선 1개."""
    b = Builder(layer_names)
    labels = _c02_geometry(b, Transform(), hidden=False)
    box4 = (-1500, -1500, 7600, 4500)
    vp = _plan_sheet(b, box4)
    for p, name in labels:
        _room_label(b, vp, p, name)
    marks = b.ensure_layer("82")
    b.ensure_layer("AREA-HAT")
    sheet = b.add_sheet(Sheet("평면도", (0, -40000), above_title="도배마감"))
    wvp = Viewport(
        center=(21000, -40000 + 15500),
        width=vp.width,
        height=vp.height,
        view_center=vp.view_center,
        view_height=vp.view_height,
        frozen=["Fur_B", "ac", "c-door", "tile", "전기", "조명"],
    )
    sheet.viewports.append(wvp)
    lines = [  # (모형 시작, 모형 끝, ACI, 기대 벽 점, 실 이름)
        ((300, 2900), (2700, 2900), 30, (1500, 3075), "회의실"),
        ((100, 300), (100, 2700), 3, (-75, 1500), "회의실"),
        ((1600, 100), (2700, 100), 5, (2000, -75), "회의실"),
        ((3400, 100), (5800, 100), 30, (4600, -75), "사무실"),
    ]
    stray = ((3400, 2900), (3800, 2900), 6)
    fill_model = _rect(3300, 300, 5900, 2700)

    def draw(layout: Any) -> None:
        for a, c, aci, _, _ in lines:
            layout.add_lwpolyline(
                [wvp.to_paper(a), wvp.to_paper(c)],
                dxfattribs={"layer": marks, "color": aci, "const_width": 60},
            )
        layout.add_lwpolyline(
            [wvp.to_paper(stray[0]), wvp.to_paper(stray[1])],
            dxfattribs={"layer": marks, "color": stray[2], "const_width": 60},
        )
        hatch = layout.add_hatch(color=3, dxfattribs={"layer": "AREA-HAT"})
        hatch.paths.add_polyline_path([wvp.to_paper(p) for p in fill_model], is_closed=True)
        for i, (aci, text, _) in enumerate(WALLPAPER_LEGEND):
            y = -40000 + 24000 - i * 1200
            layout.add_lwpolyline(
                [(34000, y), (34800, y)], dxfattribs={"layer": marks, "color": aci, "const_width": 60}
            )
            layout.add_text(text, height=250, dxfattribs={"layer": "0", "insert": (35100, y - 100)})

    sheet.draw.append(draw)
    legend = {aci: (text, hx) for aci, text, hx in WALLPAPER_LEGEND}
    b.expected["wall_notes"] = [
        {"wall_point": list(pt), "room": room, "label": legend[aci][0], "color_hex": legend[aci][1]}
        for _, _, aci, pt, room in lines
    ]
    b.expected["fill"] = {"room": "사무실", "label": legend[3][0]}
    b.expected["warnings"].append("PLAN-072")
    return b


def case_c16(layer_names: dict[str, str] | None = None) -> Builder:
    """`천장 h240`, `c-door` 외곽 + `+150` / 숫자 없는 외곽, 조명 블록 원형 124 ×4·사각 927 ×1, 기호표 L1~L2."""
    b = Builder(layer_names)
    inner = _box_room(b, 5000, 4000, [Opening((600, 0), (1500, 0), "door", swing_side=1)])
    b.finish_rooms([("거실", inner)])
    cdoor, light = b.ensure_layer("c-door"), b.ensure_layer("조명")
    sched = b.ensure_layer("전기-조명")
    zone = _rect(1500, 1250, 3500, 2750)
    b.msp.add_lwpolyline(zone, close=True, dxfattribs={"layer": cdoor})
    b.msp.add_text("+150", height=150, dxfattribs={"layer": cdoor, "insert": (2400, 2000)})
    b.msp.add_lwpolyline(_rect(300, 3300, 1200, 3800), close=True, dxfattribs={"layer": cdoor})
    dl = _furniture_block(b, "DL124", 124, 124, circle_r=62)
    sq = _furniture_block(b, "SQ927", 927, 927)
    downs = [(700, 700), (4300, 700), (700, 3500), (4300, 3300)]
    for p in downs:
        b.msp.add_blockref(dl, p, dxfattribs={"layer": light})
    b.msp.add_blockref(sq, (2500, 2000), dxfattribs={"layer": light})
    box4 = (-1500, -1500, 6500, 5500)
    vp = _plan_sheet(b, box4)
    _room_label(b, vp, (2500, 3000), "거실")
    ceil = b.add_sheet(Sheet("천장도", (0, -40000)))
    cvp = Viewport(
        center=(21000, -40000 + 15500),
        width=vp.width,
        height=vp.height,
        view_center=vp.view_center,
        view_height=vp.view_height,
        frozen=["F-DOOR", "f 라인", "tile"],
    )
    ceil.viewports.append(cvp)
    ceil.texts.append((cvp.to_paper((2500, 500)), "천장 h240", 200))

    def table(layout: Any) -> None:
        x, y = 30000, -40000 + 26000
        rows = [
            ("L1", "round", "LED 다운라이트 3인치", "3000K", "10W"),
            ("L2", "square", "LED 방등", "4000K", "50W"),
        ]
        for i, (code, shape, name, k, w) in enumerate(rows):
            yy = y - i * 1500
            layout.add_text(code, height=250, dxfattribs={"layer": sched, "insert": (x, yy - 125)})
            if shape == "round":
                layout.add_circle((x + 1500, yy), 150, dxfattribs={"layer": sched})
            else:
                layout.add_lwpolyline(
                    _rect(x + 1300, yy - 200, x + 1700, yy + 200), close=True, dxfattribs={"layer": sched}
                )
            for dx, text in ((2500, name), (7000, k), (8500, w)):
                layout.add_text(text, height=200, dxfattribs={"layer": sched, "insert": (x + dx, yy - 100)})

    ceil.draw.append(table)
    b.expected["ceiling_height"] = 2400
    b.expected["zones"] = [{"height": 2550, "center": _center(zone)}]
    b.expected["lights"] = [
        *(
            {"center": list(p), "kind": "downlight", "schedule_code": "L1", "color_temp_k": 3000, "z": 2400}
            for p in downs
        ),
        {
            "center": [2500, 2000],
            "kind": "ceiling_light",
            "schedule_code": "L2",
            "color_temp_k": 4000,
            "z": 2550,
        },
    ]
    return b


def case_c17(layer_names: dict[str, str] | None = None) -> Builder:
    """평면도 시트에 실 이름 없음, 입면 시트 2장 (도면틀 위 구분 이름 `거실`, `주방`)."""
    b = Builder(layer_names)
    _c02_geometry(b, Transform(), hidden=False)
    _plan_sheet(b, (-1500, -1500, 7600, 4500))
    _elevation_sheet(b, (0, -40000), (0, 0, 3000, 3000), 2400, faces=("A", "C"), above_title="거실")
    _elevation_sheet(b, (50000, -40000), (3100, 0, 6100, 3000), 2400, faces=("A", "C"), above_title="주방")
    b.expected["names"] = [{"inside": [1500, 1500], "name": "거실"}, {"inside": [4600, 1500], "name": "주방"}]
    return b


CASES: dict[str, Callable[..., Builder]] = {
    "c01_box_room": case_c01,
    "c02_two_rooms": case_c02,
    "c03_l_shape": case_c03,
    "c08_multi_plans": case_c08,
    "c09_no_sheet": case_c09,
    "c10_rotated": case_c10,
    "c12_noise": case_c12,
    "c04_with_elevation": case_c04,
    "c05_ch_text": case_c05,
    "c06_doors": case_c06,
    "c07_furniture": case_c07,
    "c11_errors": case_c11,
    "c13_builtins": case_c13,
    "c14_floor_pattern": case_c14,
    "c15_wallpaper": case_c15,
    "c16_ceiling_lights": case_c16,
    "c17_names_from_elevation": case_c17,
}


def build_case(
    name: str, out_dir: Path, layer_names: dict[str, str] | None = None
) -> tuple[Path, dict[str, Any]]:
    """케이스 하나를 out_dir에 DXF로 저장하고 (경로, 골든 정보)를 돌려준다."""
    b = CASES[name](layer_names)
    path = Path(out_dir) / f"{name}.dxf"
    b.save(path)
    return path, b.expected


def main(argv: Sequence[str] | None = None) -> int:
    """모든 케이스를 testdata/synthetic/ 에 다시 만든다."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("cases", nargs="*", default=list(CASES))
    a = ap.parse_args(argv)
    for name in a.cases:
        path, expected = build_case(name, a.out / "dxf")
        exp_path = a.out / "expected" / f"{name}.json"
        exp_path.parent.mkdir(parents=True, exist_ok=True)
        exp_path.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path} ({path.stat().st_size // 1024}KB)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
