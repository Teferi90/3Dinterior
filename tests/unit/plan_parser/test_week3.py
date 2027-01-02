"""① 도면 해석기 3주차: 실제 도면 두 건에서 나온 작도 방식을 합성 도면으로 다시 만든 검사.

벽 채움·문지방·양쪽 열림 문·벽 밖 미닫이, 창틀만 있는 외벽과 발코니, 평면 바깥 실 이름표,
낱개 선 붙박이, 붙은 가구 나누기, 침대 기호, 여백의 제품 사양, 견본 아래 범례 문자.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from make_test_dxf import (
    ELEV_LAYER,
    Builder,
    Opening,
    Sheet,
    Transform,
    Viewport,
    _elevation_sheet,
    _plan_sheet,
    _rect,
    _room_label,
)
from shapely.geometry import Polygon
from shapely.ops import unary_union

from interior3d.common.scene_model import schema_errors, validate_semantics
from interior3d.common.warnings import Notices
from interior3d.plan_parser import LayerMap, parse_drawing
from interior3d.plan_parser.room_names import Tag, is_room_word, match_tags

from .conftest import SYN, parsed

DOOR = Opening((600, 0), (1500, 0), "door", swing_side=1)


@pytest.fixture
def run(tmp_path: Path, settings, layer_map: LayerMap):
    """합성 도면을 저장하고 해석한 장면 (스키마 검사 포함)."""

    def _run(b: Builder) -> dict:
        path = tmp_path / "case.dxf"
        b.save(path)
        scene = parse_drawing([path], settings, layer_map, project_id="test").scene.to_dict()
        assert schema_errors(scene) == [] and validate_semantics(scene) == []
        return scene

    return _run


def _room(w: float = 5000, h: float = 4000, openings: tuple[Opening, ...] = (DOOR,)) -> Builder:
    b = Builder()
    b.walls_from_room([(0, 0), (w, 0), (w, h), (0, h)], 150, openings)
    for name in ("FUR", "Fur_B"):
        b.ensure_layer(name)
    return b


def _line(b: Builder, layer: str, p: tuple, q: tuple, hidden: bool = False) -> None:
    b.msp.add_line(p, q, dxfattribs={"layer": layer, **({"linetype": "HIDDEN"} if hidden else {})})


def _box(b: Builder, layer: str, x0: float, y0: float, x1: float, y1: float, hidden: bool = False) -> None:
    r = _rect(x0, y0, x1, y1)
    for p, q in zip(r, [*r[1:], r[0]], strict=True):
        _line(b, layer, p, q, hidden)


def _codes(s: dict) -> list[str]:
    return [w["code"] for w in s["warnings"]]


def _bounds(item: dict) -> list[float]:
    return [round(v) for v in Polygon(item["outline"]).bounds]


def _wall_area(s: dict) -> float:
    return unary_union([Polygon(w["outline"]) for w in s["walls"]]).area


# ---------------------------------------------------------------- 벽·문


#: _room()의 벽 채움 (문 자리 제외)
RING = [
    (-150, -150, 600, 0),
    (1500, -150, 5150, 0),
    (-150, 4000, 5150, 4150),
    (-150, 0, 0, 4000),
    (5000, 0, 5150, 4000),
]


def _fill(b: Builder, *rects: tuple[float, float, float, float]) -> None:
    layer = b.layer("column_fill")
    for r in rects:
        hatch = b.msp.add_hatch(color=8, dxfattribs={"layer": layer})
        hatch.paths.add_polyline_path(_rect(*r), is_closed=True)


def test_solid_fill_is_the_wall_section(run) -> None:
    """단색 벽 채움이 있으면 채움이 벽 단면: 벽 선과 바닥 선 사이(450mm)를 벽으로 만들지 않는다."""
    b = _room()
    _fill(b, *RING)
    _line(b, b.layer("wall"), (0, 3550), (5000, 3550))
    s = run(b)
    ring = 5300 * 4300 - 5000 * 4000
    assert _wall_area(s) == pytest.approx(ring, rel=0.005)
    assert Polygon(s["rooms"][0]["outline"]).area == pytest.approx(5000 * 4000, rel=0.005)
    assert "PLAN-001" in _codes(s)  # 짝 없는 바닥 선은 경고로 남는다


def test_threshold_lines_do_not_close_the_door(run) -> None:
    """문 자리를 가로지르는 문지방 선 두 개가 벽이 되어 문을 막지 않는다 (벽 채움이 있는 도면)."""
    b = _room()
    _fill(b, *RING)
    for y in (0, -150):
        _line(b, b.layer("wall"), (600, y), (1500, y))
    s = run(b)
    doors = [o for o in s["openings"] if o["type"] == "door"]
    assert [d["width"] for d in doors] == [pytest.approx(900, abs=1)]
    assert "PLAN-010" not in _codes(s)


def test_two_way_door_is_one_door(run) -> None:
    """안팎으로 다 열리는 문(경첩이 같은 호 두 개)은 문 하나이고 PLAN-010이 없다."""
    b = _room()
    b.msp.add_arc((600, 0), 900, 270, 360, dxfattribs={"layer": b.layer("door")})
    s = run(b)
    assert len([o for o in s["openings"] if o["type"] == "door"]) == 1
    assert "PLAN-010" not in _codes(s)


def test_sliding_leaf_drawn_on_the_wall_face(run) -> None:
    """벽면 바깥쪽에 붙여 그린 미닫이 문짝도 그 벽 틈의 문이다."""
    b = _room(openings=(Opening((600, 0), (1500, 0), "none"),))
    for y in (20, 50):
        _line(b, b.layer("door"), (600, y), (1500, y))
    s = run(b)
    assert [(o["type"], o["swing"]) for o in s["openings"]] == [("door", "sliding")]
    assert "PLAN-012" in _codes(s)


# ---------------------------------------------------------------- 창틀 띠와 발코니


def _balcony() -> Builder:
    """방(5000×3000)과 발코니(5000×1200). 둘 사이와 바깥 면은 벽 없이 창틀 선만."""
    b = Builder()
    wall, win = b.layer("wall"), b.layer("window")
    for pts in (
        [(0, 4500), (0, 0), (600, 0)],
        [(-150, 4500), (-150, -150), (600, -150)],
        [(1500, 0), (5000, 0), (5000, 4500)],
        [(1500, -150), (5150, -150), (5150, 4500)],
    ):
        b.msp.add_lwpolyline(pts, dxfattribs={"layer": wall})
    b._opening(DOOR, (1, 0), (0, 1), 150, Transform(), "wall", True)
    for x0, x1 in ((-150, 0), (5000, 5150)):
        _line(b, wall, (x0, 4500), (x1, 4500))
    for y0 in (3000, 4350):
        for dy in (0, 50, 100, 150):
            _line(b, win, (0, y0 + dy), (5000, y0 + dy))
    return b


def test_window_only_walls_split_the_balcony(run) -> None:
    """벽 선 없이 창틀 선만 있는 곳은 창이 있는 벽이 되고, 그 너머 발코니가 따로 나온다."""
    b = _balcony()
    vp = _plan_sheet(b, (-1500, -1500, 6500, 6000))
    _room_label(b, vp, (2500, 1500), "거실")
    s = run(b)
    areas = {r["name"]: Polygon(r["outline"]).area / 1e6 for r in s["rooms"]}
    assert areas == {"거실": pytest.approx(15.0, rel=0.02), "발코니-1": pytest.approx(6.0, rel=0.02)}
    windows = [o for o in s["openings"] if o["type"] == "window"]
    assert [round(o["width"]) for o in windows] == [pytest.approx(5000, abs=5)] * 2
    assert "PLAN-025" in _codes(s)


# ---------------------------------------------------------------- 실 이름표


def test_names_from_tags_outside_the_plan(run) -> None:
    """평면 바깥에 적은 `이름 / 면적` 표: 면적과 거리로 방을 찾고, `연구방1,2`는 두 방에 나눈다."""
    b = Builder()
    b.walls_from_room(_rect(0, 0, 11200, 3000), 150, [DOOR])
    b.wall_strip((3000, 0), (3000, 3000), 100)
    b.wall_strip((6100, 0), (6100, 3000), 100)
    vp = _plan_sheet(b, (-1500, -1500, 12700, 4500))
    for model_p, name, area in (((3000, 6000), "연구방1,2", 9.0), ((9000, 6000), "자료실", 15.6)):
        x, y = vp.to_paper(model_p)
        b.sheets[-1].texts += [((x, y), name, 300), ((x, y - 450), f"{area}㎡", 200)]
    s = run(b)
    names = [r["name"] for r in sorted(s["rooms"], key=lambda r: r["outline"][0][0])]
    assert names == ["연구방 1", "연구방 2", "자료실"]
    assert "PLAN-020" not in _codes(s) and "PLAN-024" not in _codes(s)
    assert "PLAN-023" not in _codes(s)  # 15.0㎡와 15.6㎡는 4% 차이


def test_tags_joined_or_reported() -> None:
    """벽 없이 이어진 공간은 표 두 개의 합으로 찾고, 짝이 없는 표는 PLAN-024."""
    rooms = {"R-001": Polygon(_rect(0, 0, 5000, 4000)), "R-002": Polygon(_rect(6000, 0, 9000, 3000))}
    notices = Notices()
    tags = [
        Tag("안내", 8.0, (0, 6000)),
        Tag("공용", 12.0, (0, 8000)),
        Tag("회의실", 9.7, (7000, 5000)),
        Tag("기계실", 40.0, (0, 0)),
    ]
    assert match_tags(tags, rooms, notices) == {"R-001": "공용·안내", "R-002": "회의실"}
    assert sorted(w["code"] for w in notices.to_list()) == ["PLAN-023", "PLAN-024"]


def test_appliance_text_is_not_a_room_name() -> None:
    assert is_room_word("세탁실") and is_room_word("거실 화장실")
    assert not is_room_word("세탁기") and not is_room_word("오븐")


# ---------------------------------------------------------------- 붙박이


def test_builtins_from_open_lines(run) -> None:
    """낱개 선으로 그린 장: 대각선 칸(한 변은 벽), 벽 앞 숨은선 = 상부장, 그 아래 앞선 = 하부장."""
    b = _room()
    # 오른쪽 위 벽에 붙은 옷장 두 칸. 벽 쪽 변은 그리지 않는다
    for x in (3000, 4000):
        _line(b, "FUR", (x, 3400), (x, 4000))
    _line(b, "FUR", (3000, 3400), (4000, 3400))
    _line(b, "FUR", (4000, 3400), (5000, 3400))
    _line(b, "FUR", (3000, 3400), (4000, 4000))
    _line(b, "FUR", (4000, 3400), (5000, 4000))
    # 아래 벽의 주방: 작업대 앞선 600, 상부장 숨은선 300
    _line(b, "FUR", (2000, 600), (5000, 600))
    _line(b, "FUR", (2000, 0), (2000, 600))
    _line(b, "FUR", (2000, 300), (5000, 300), hidden=True)
    s = run(b)
    got = sorted((x["kind"], x["symbol"], *_bounds(x)) for x in s["builtins"])
    assert got == [
        ("base_cabinet", "none", 2000, 0, 5000, 600),
        ("tall_cabinet", "single_diagonal", 3000, 3400, 4000, 4000),
        ("tall_cabinet", "single_diagonal", 4000, 3400, 5000, 4000),
        ("wall_cabinet", "hidden_outline", 2000, 0, 5000, 300),
    ]


# ---------------------------------------------------------------- 이동 가구


def _by_label(s: dict) -> dict[str, dict]:
    return {f.get("label", ""): f for f in s["furniture"]}


def test_touching_furniture_split_by_dims(run) -> None:
    """붙여 그린 책상과 책장을 치수 문자 크기로 나눈다."""
    b = _room()
    _box(b, "FUR", 1000, 1500, 2800, 2200)
    _box(b, "FUR", 2800, 1500, 3200, 2700)
    b.model_text((1500, 1900), "책상", 120)
    b.model_text((1500, 1700), "1800*700", 100)
    b.model_text((2850, 2300), "책장", 100)
    b.model_text((2850, 2100), "1200*400*2000", 60)
    s = run(b)
    got = _by_label(s)
    assert len(s["furniture"]) == 2
    assert got["책상"]["size"][:2] == [1800, 700]
    assert got["책장"]["size"] == [1200, 400, 2000] and got["책장"]["size_source"] == "plan"


def test_hidden_box_under_desk_is_separate(run) -> None:
    """책상 아래 숨은선 상자(서랍장)는 책상과 따로 나온다."""
    b = _room()
    _box(b, "FUR", 1000, 1500, 2800, 2200)
    box = _rect(1020, 1520, 1540, 1920)  # 실제 도면 1처럼 닫힘 표시 없이 처음 점으로 돌아온 폴리라인
    b.msp.add_lwpolyline([*box, box[0]], dxfattribs={"layer": "FUR", "linetype": "HIDDEN"})
    s = run(b)
    assert sorted(f["size"][:2] for f in s["furniture"]) == [[520, 400], [1800, 700]]


def test_bed_symbol(run) -> None:
    """모서리 둘에서 맞은편 변 가운데로 모이는 V자 선 = 침대 (PLAN-054 안내)."""
    b = _room()
    _box(b, "Fur_B", 2000, 1000, 3600, 3000)
    _line(b, "Fur_B", (2000, 1000), (2800, 3000))
    _line(b, "Fur_B", (3600, 1000), (2800, 3000))
    s = run(b)
    assert [(f.get("label"), f["size"][:2]) for f in s["furniture"]] == [("침대", [2000, 1600])]
    assert "PLAN-054" in _codes(s)
    assert not s["builtins"]


def test_height_from_spec_text_in_the_margin(run) -> None:
    """시트 여백의 제품 사양 `*김치냉장고 w595*h1853*d688`을 크기가 같은 가전에 붙인다."""
    b = _room()
    _box(b, "Fur_B", 2000, 1000, 2595, 1688)
    b.model_text((2050, 1300), "김치냉장고", 80)
    _plan_sheet(b, (-1500, -1500, 6500, 5500))
    b.sheets[-1].texts.append(((36000, 20000), "*김치냉장고 w595*h1853*d688", 200))
    s = run(b)
    assert _by_label(s)["김치냉장고"]["size"] == [688, 595, 1853]


# ---------------------------------------------------------------- 도배마감


def _wallpaper(ceiling_shape: bool) -> Builder:
    """범례 문자를 견본 아래에 적은 도배마감 시트. 색 채움 하나는 방 가운데."""
    b = _room()
    vp = _plan_sheet(b, (-1500, -1500, 6500, 5500))
    _room_label(b, vp, (2500, 2000), "거실")
    for name in ("82", "AREA-HAT", "c-door"):
        b.ensure_layer(name)
    if ceiling_shape:
        b.msp.add_lwpolyline(_rect(1000, 1000, 4000, 3000), close=True, dxfattribs={"layer": "c-door"})
    sheet = b.add_sheet(Sheet("평면도", (0, -40000), above_title="도배마감"))
    wvp = Viewport((21000, -24500), vp.width, vp.height, vp.view_center, vp.view_height)
    sheet.viewports.append(wvp)

    def draw(layout) -> None:
        def mark(p: tuple, q: tuple, aci: int) -> None:
            layout.add_lwpolyline([p, q], dxfattribs={"layer": "82", "color": aci, "const_width": 60})

        mark(wvp.to_paper((300, 3900)), wvp.to_paper((4700, 3900)), 30)
        hatch = layout.add_hatch(color=3, dxfattribs={"layer": "AREA-HAT"})
        hatch.paths.add_polyline_path(
            [wvp.to_paper(p) for p in _rect(1000, 1000, 4000, 3000)], is_closed=True
        )
        for i, (aci, text) in enumerate(((30, "*가 제품  101"), (3, "*나 제품 202"))):
            y = -16000 - i * 1500
            mark((34000, y), (36000, y), aci)
            layout.add_text(text, height=150, dxfattribs={"layer": "0", "insert": (34000, y - 300)})

    sheet.draw.append(draw)
    return b


def test_legend_text_under_the_sample(run) -> None:
    s = run(_wallpaper(ceiling_shape=False))
    notes = [n for n in s["rooms"][0]["finish_notes"] if n["surface"] == "wall"]
    assert {n["label"] for n in notes} == {"가 제품 101", "나 제품 202"}
    assert "PLAN-072" not in _codes(s) and "PLAN-074" not in _codes(s)


def test_fill_on_ceiling_shape_is_a_ceiling_note(run) -> None:
    """색 채움이 천장 모양 선과 같은 자리면 벽 전체가 아니라 천장 일부의 마감이다."""
    s = run(_wallpaper(ceiling_shape=True))
    notes = s["rooms"][0]["finish_notes"]
    assert [n["label"] for n in notes if n["surface"] == "ceiling"] == ["나 제품 202 (일부 영역)"]
    assert {n["label"] for n in notes if n["surface"] == "wall"} == {"가 제품 101"}
    assert "PLAN-074" in _codes(s)


def test_synthetic_cases_have_no_new_names_or_warnings() -> None:
    """기존 합성 도면에는 추측으로 붙이는 이름(발코니·침대)이 나오지 않는다."""
    for path in sorted((SYN / "dxf").glob("c*.dxf")):
        codes = {w["code"] for w in parsed(path.stem).scene.to_dict()["warnings"]}
        assert not codes & {"PLAN-024", "PLAN-025", "PLAN-054", "PLAN-074"}, path.stem


# ---------------------------------------------------------------- 가구 앞뒤


@pytest.mark.parametrize(
    ("box", "rotation"),
    [
        ((2000, 20, 4000, 900), 180),  # 아래 벽에 등 → 앞이 +Y
        ((2000, 3100, 4000, 3980), 0),  # 위 벽에 등 → 앞이 -Y
        ((20, 1500, 900, 3500), 90),  # 왼쪽 벽에 등 → 앞이 +X
        ((4100, 1500, 4980, 3500), -90),  # 오른쪽 벽에 등 → 앞이 -X
        ((2000, 1500, 4000, 2400), 0),  # 벽에서 떨어진 가구는 그대로
    ],
)
def test_loose_furniture_backs_to_wall(run, box: tuple, rotation: float) -> None:
    """낱선으로 그린 가구는 벽에 등을 대고 놓는다 (0도 = 정면이 -Y)."""
    b = _room()
    _box(b, "Fur_B", *box, hidden=True)
    (f,) = run(b)["furniture"]
    assert f["rotation"] == pytest.approx(rotation, abs=0.1) and f["size"][0] == pytest.approx(2000)


# ---------------------------------------------------------------- PC 렌더 점검에서 나온 것 (TV, 원, 우물천장)


def test_tv_stands_on_its_cabinet(run) -> None:
    """TV 이름은 얇은 화면에 붙고, 화면은 장 위에 16:9로 선다. 화면에 붙은 몸체 선은 따로 놓지 않는다."""
    b = _room()
    _box(b, "FUR", 1000, 3490, 3600, 3990)  # 장
    _box(b, "FUR", 1600, 3660, 3000, 3700)  # 화면
    _box(b, "FUR", 1800, 3700, 2800, 3820)  # 몸체
    b.ensure_layer("0")
    b.msp.add_text("55인치tv", height=100, dxfattribs={"layer": "0", "insert": (2000, 3300)})
    s = run(b)
    stand, tv = sorted(s["furniture"], key=lambda f: -f["size"][1])
    assert len(s["furniture"]) == 2 and stand["label"] == "TV장" and stand["size"] == [2600, 500, 500]
    assert tv["label"] == "55인치tv" and tv["position"][2] == 500
    assert tv["size"] == [1400, 40, pytest.approx(787.5)] and tv["rotation"] == stand["rotation"] == 0
    assert "PLAN-055" in _codes(s)


def test_circles_make_an_upright_box(run) -> None:
    """원만 모인 물건은 기울이지 않고 도면 축에 맞춘 상자로 둔다."""
    b = _room()
    for c in ((2000, 2000), (2260, 2210), (2050, 2430)):
        b.msp.add_circle(c, 250, dxfattribs={"layer": "Fur_B"})
    (f,) = run(b)["furniture"]
    assert f["rotation"] % 90 == 0
    assert f["size"][:2] == [pytest.approx(930, abs=2), pytest.approx(760, abs=2)]


def _well(top: float, label: str | None = None) -> Builder:
    b = _room()
    layer = b.ensure_layer("c-door")
    b.msp.add_lwpolyline(_rect(1500, 1200, 3600, 2800), close=True, dxfattribs={"layer": layer})
    if label:
        b.msp.add_text(label, height=150, dxfattribs={"layer": layer, "insert": (2400, 2000)})
    vp = _plan_sheet(b, (-1500, -1500, 6500, 5500))
    _room_label(b, vp, (2500, 500), "거실")
    step = {"A": [((1500, 4000), (3600, 4000), 2400, top)]} if top else None
    _elevation_sheet(b, (0, -40000), (0, 0, 5000, 4000), 2400, step, title="입면도 거실")
    return b


@pytest.mark.parametrize(
    ("top", "label", "height", "source"),
    [(2895, None, 2895, "elevation"), (0, None, None, None), (2895, "+150", 2550, "plan")],
)
def test_ceiling_well_height_from_elevation(run, top, label, height, source) -> None:
    """숫자 없는 우물천장 외곽은 같은 자리에 솟은 상자가 입면도에 있을 때만 그 높이로 읽는다."""
    s = run(_well(top, label))
    zones = s["rooms"][0].get("ceiling_zones", [])
    assert s["rooms"][0]["ceiling_height"] == 2400
    assert [(z["height"], z["height_source"]) for z in zones] == ([(height, source)] if height else [])


# ---------------------------------------------------------------- 천장 단면 (FR-15g): 간접조명 단, 커튼박스, 내림천장


def _sectioned(
    rects: list[tuple], lamps: list[tuple] = (), marks: list[list] = (), well: bool = True
) -> Builder:
    """A 입면(북쪽 벽, 가로축 = X)에 단면 사각형 (x0, x1, 아래, 위)과 조명 십자 블록 (x, z)을 그린 거실."""
    b = _room()
    layer = b.ensure_layer("c-door")
    if well:
        b.msp.add_lwpolyline(_rect(1500, 1200, 3600, 2800), close=True, dxfattribs={"layer": layer})
    for pts in marks:
        b.msp.add_lwpolyline(pts, close=len(pts) > 2, dxfattribs={"layer": layer})
    vp = _plan_sheet(b, (-1500, -1500, 6500, 5500))
    _room_label(b, vp, (2500, 500), "거실")
    items = {"A": [((x0, 4000), (x1, 4000), lo, hi) for x0, x1, lo, hi in rects]}
    _elevation_sheet(b, (0, -40000), (0, 0, 5000, 4000), 2400, items, title="입면도 거실")
    sheet = b.sheets[-1]
    view = sheet.viewports[0]
    mark = b.doc.blocks.new("lamp-mark")
    mark.add_line((-27, 0), (27, 0))
    mark.add_line((0, -30), (0, 30))

    def draw(layout) -> None:
        for x, z in lamps:
            at = (view.to_paper((x, 4000))[0], view.center[1] + view.height / 2 + 1500 + z)
            layout.add_blockref("lamp-mark", at, dxfattribs={"layer": ELEV_LAYER})

    sheet.draw.append(draw)
    return b


WELL = (1500, 3600, 2400, 2895)
LEDGE = [
    (1500, 1590, 2400, 2409),  # 아래 선반
    (1570, 1590, 2400, 2450),  # 턱
    (1500, 2050, 2495, 2515),  # 위 선반
    (2030, 2050, 2495, 2565),
    (1500, 1960, 2515, 2895),  # 위 선반 위의 막음
]


def test_cove_ledges_and_lights_from_section(run) -> None:
    """입면 단면의 선반·턱·막음은 그 변에만 만들고, 조명은 십자 기호가 있는 홈에만 둔다."""
    s = run(_sectioned([WELL, *LEDGE], lamps=[(1540, 2434)]))
    parts = {
        (*(round(v) for v in Polygon(p["outline"]).bounds), p["bottom"], p["top"])
        for p in s["rooms"][0]["ceiling_parts"]
    }
    assert parts == {
        (1500, 1200, 1590, 2800, 2400, 2409),
        (1570, 1200, 1590, 2800, 2409, 2450),
        (1500, 1200, 2050, 2800, 2495, 2515),
        (2030, 1200, 2050, 2800, 2515, 2565),
        (1500, 1200, 1960, 2800, 2515, 2895),
    }
    (lamp,) = [li for li in s["lights"] if li["kind"] == "cove_light"]
    assert lamp["position"] == [1535, 2000, 2434] and lamp["size_mm"][0] == 1600 and lamp["rotation"] == 90
    assert "PLAN-049" in _codes(s) and "PLAN-048" not in _codes(s)


def test_shelf_without_lip_is_not_a_cove(run) -> None:
    """턱이 없는 선은 간접조명 단으로 읽지 않는다."""
    s = run(_sectioned([WELL, (1500, 1590, 2400, 2409), (1500, 2050, 2495, 2515)], lamps=[(1540, 2434)]))
    assert s["rooms"][0]["ceiling_zones"][0]["height"] == 2895
    assert "ceiling_parts" not in s["rooms"][0] and not s.get("lights")


def test_wall_recess_and_bar_lights(run) -> None:
    """벽과 천장도 선 사이의 좁은 띠는 입면에 솟은 상자가 있을 때 커튼박스. 바 조명은 그 안의 것만 읽는다."""
    line = [[(200, 0), (200, 4000)]]
    b = _sectioned([(0, 200, 2400, 2550)], marks=line, well=False)
    b.ensure_layer("조명")
    for x in (80, 3000):
        b.msp.add_lwpolyline(_rect(x, 1000, x + 30, 2200), close=True, dxfattribs={"layer": "조명"})
    s = run(b)
    (zone,) = s["rooms"][0]["ceiling_zones"]
    assert zone["height"] == 2550 and _bounds(zone) == [0, 0, 200, 4000]
    (bar,) = s["lights"]
    assert bar["kind"] == "line_light" and bar["position"] == [95, 1600, 2550]


def test_wall_line_without_elevation_is_ignored(run) -> None:
    """입면도로 확인되지 않는 벽 쪽 띠는 만들지 않는다."""
    s = run(_sectioned([], marks=[[(200, 0), (200, 4000)]], well=False))
    assert "ceiling_zones" not in s["rooms"][0]


def test_dropped_ceiling_around_well(run) -> None:
    """우물을 둘러싼 내림천장은 입면의 낮은 단 높이로 읽고, 우물은 그 안에 남는다."""
    plate = [[(1000, 400), (4200, 400), (4200, 3600), (1000, 3600)]]
    s = run(_sectioned([WELL, (1000, 4200, 2355, 2400)], marks=plate))
    assert sorted(z["height"] for z in s["rooms"][0]["ceiling_zones"]) == [2355, 2895]


def test_tv_stand_height_from_elevation(run) -> None:
    """TV장 높이는 그 벽 입면에 그린 상자에서 읽는다."""
    b = _sectioned([(980, 3620, 0, 430)], well=False)
    _box(b, "FUR", 1000, 3490, 3600, 3990)
    _box(b, "FUR", 1600, 3660, 3000, 3700)
    b.ensure_layer("0")
    b.msp.add_text("55인치tv", height=100, dxfattribs={"layer": "0", "insert": (2000, 3300)})
    s = run(b)
    stand = next(f for f in s["furniture"] if f["label"] == "TV장")
    tv = next(f for f in s["furniture"] if f["label"] == "55인치tv")
    assert stand["size"][2] == 430 and stand["size_source"] == "elevation" and tv["position"][2] == 430
