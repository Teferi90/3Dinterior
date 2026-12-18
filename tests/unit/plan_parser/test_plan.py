"""① 도면 해석기: 벽·문·창·실 (AT-1~6), 시트·최종 평면 (AT-11·12), 잡음 (AT-14), 레이어 이름 (AT-15), id 안정성 (AT-16)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from interior3d.common.scene_model import schema_errors, validate_semantics
from interior3d.plan_parser import parse_drawing

from .conftest import SYN, expected, parsed

WEEK1_CASES = [
    "c01_box_room",
    "c02_two_rooms",
    "c03_l_shape",
    "c08_multi_plans",
    "c09_no_sheet",
    "c10_rotated",
    "c12_noise",
]


def _scene(case: str, **kw) -> dict:
    return parsed(case, **kw).scene.to_dict()


def _codes(scene: dict) -> list[str]:
    return [w["code"] for w in scene["warnings"]]


def _walls_union(scene: dict):
    return unary_union([Polygon(w["outline"]) for w in scene["walls"]])


def _region(r: dict) -> Polygon:
    return Polygon(r["exterior"], r["holes"])


@pytest.mark.parametrize("case", WEEK1_CASES)
def test_at01_schema_and_semantics(case: str) -> None:
    """AT-1 해석 결과가 scene.schema.json과 validate_semantics를 통과 (1주차 케이스)."""
    s = _scene(case)
    assert schema_errors(s) == []
    assert validate_semantics(s) == []
    assert s["revision"]["number"] == 0 and s["source"]["files"] == [f"{case}.dxf"]


def test_at02_c01_walls_and_room() -> None:
    """AT-2 c01: 벽 외곽이 골든 벽 영역과 ±1mm, 실 1개 면적 ±0.1%."""
    s, exp = _scene("c01_box_room"), expected("c01_box_room")
    assert len(s["walls"]) == 4 and {w["kind"] for w in s["walls"]} == {"wall"}
    golden = _region(exp["wall_regions"][0])
    got = _walls_union(s)
    assert got.symmetric_difference(golden).area < 1.0 * golden.length  # 경계가 1mm 넘게 어긋나지 않음
    for w in s["walls"]:
        for p in w["outline"]:
            assert golden.boundary.distance(Point(p)) <= 1.0 or golden.buffer(-1).contains(Point(p)), p
    assert len(s["rooms"]) == 1
    room = s["rooms"][0]
    assert room["name"] == "방"
    assert Polygon(room["outline"]).area == pytest.approx(exp["rooms"][0]["area"], rel=1e-3)


def test_at03_c01_door_and_window() -> None:
    """AT-3 c01: 여닫이문 폭 900±1, 열림 방향 골든 값, 소속 벽이 맞음. 창 폭 ±5mm."""
    s, exp = _scene("c01_box_room"), expected("c01_box_room")
    walls = {w["id"]: Polygon(w["outline"]) for w in s["walls"]}
    doors = [o for o in s["openings"] if o["type"] == "door"]
    wins = [o for o in s["openings"] if o["type"] == "window"]
    gd = next(o for o in exp["openings"] if o["type"] == "door")
    gw = next(o for o in exp["openings"] if o["type"] == "window")
    assert len(doors) == 1 and len(wins) == 1
    d, w = doors[0], wins[0]
    assert d["width"] == pytest.approx(900, abs=1)
    assert d["swing"] == gd["swing"]
    assert d["center"] == pytest.approx(gd["center"], abs=1)
    assert d["rotation"] == pytest.approx(gd["rotation"], abs=0.5)
    assert walls[d["wall_id"]].buffer(1).contains(Point(d["center"]))
    assert w["width"] == pytest.approx(gw["width"], abs=5)
    assert walls[w["wall_id"]].buffer(1).contains(Point(w["center"]))
    assert (d["sill_height"], d["head_height"]) == (0, 2100)
    assert (w["sill_height"], w["head_height"]) == (900, 2100)


def test_at04_c02_rooms_partition_hidden() -> None:
    """AT-4 c02: 실 2개, 이름이 배치 공간 문자에서 옴, 가벽은 partition, 가벽 숨은선은 벽 아님 + PLAN-003."""
    r = parsed("c02_two_rooms")
    s, exp = r.scene.to_dict(), expected("c02_two_rooms")
    assert sorted(rm["name"] for rm in s["rooms"]) == sorted(x["name"] for x in exp["rooms"])
    assert set(r.name_sources.values()) == {"plan_sheet"}
    for g in exp["rooms"]:
        room = next(rm for rm in s["rooms"] if rm["name"] == g["name"])
        assert Polygon(room["outline"]).contains(Point(g["inside"]))
        assert Polygon(room["outline"]).area == pytest.approx(g["area"], rel=1e-3)
    parts = [w for w in s["walls"] if w["kind"] == "partition"]
    assert len(parts) == 1
    hidden_x = 4500  # 숨은선 위치에는 벽이 없음
    assert not any(Polygon(w["outline"]).intersects(Point(hidden_x + 50, 1500)) for w in s["walls"])
    assert "PLAN-003" in _codes(s)
    golden = _region(exp["wall_regions"][0])
    assert _walls_union(s).symmetric_difference(golden).area < golden.length
    doors = [o for o in s["openings"] if o["type"] == "door"]
    assert sorted(d["swing"] for d in doors) == sorted(
        o["swing"] for o in exp["openings"] if o["type"] == "door"
    )


def test_at05_c03_l_shape_columns() -> None:
    """AT-5 c03: L자 실 면적 ±0.1%, 기둥 2개가 벽으로."""
    s, exp = _scene("c03_l_shape"), expected("c03_l_shape")
    assert len(s["rooms"]) == 1
    assert Polygon(s["rooms"][0]["outline"]).area == pytest.approx(exp["rooms"][0]["area"], rel=1e-3)
    squares = [w for w in s["walls"] if abs(Polygon(w["outline"]).area - 600 * 600) < 1]
    assert len(squares) == exp["columns"] == 2
    golden = _region(exp["wall_regions"][0])
    assert _walls_union(s).symmetric_difference(golden).area < golden.length


def test_at06_c10_rotated_same_as_c02() -> None:
    """AT-6 c10(c02를 30° 회전·이동): 벽 개수·문 폭·실 면적이 c02와 같음."""
    a, b = _scene("c02_two_rooms"), _scene("c10_rotated")
    assert len(a["walls"]) == len(b["walls"])
    assert sorted(o["width"] for o in a["openings"]) == pytest.approx(
        sorted(o["width"] for o in b["openings"]), abs=1
    )
    area = lambda s: sorted((rm["name"], round(Polygon(rm["outline"]).area / 1e4)) for rm in s["rooms"])  # noqa: E731
    assert area(a) == area(b)
    assert sorted(o.get("swing") or "" for o in a["openings"]) == sorted(
        o.get("swing") or "" for o in b["openings"]
    )
    rot = {round(o["rotation"]) for o in b["openings"]}
    assert rot == {30, 120}


def test_at11_c08_final_plan_from_sheet() -> None:
    """AT-11 c08: 평면도 시트 뷰포트가 가리키는 두 번째 평면, 후보 3개. --plan-candidate 1이면 첫 번째."""
    r = parsed("c08_multi_plans")
    exp = expected("c08_multi_plans")
    assert len(r.choice.candidates) == exp["candidates"] == 3
    assert r.choice.candidate.number == exp["selected_candidate"] == 2
    s = r.scene.to_dict()
    assert sorted(rm["name"] for rm in s["rooms"]) == ["사무실", "회의실"]
    assert "PLAN-080" not in _codes(s)
    r1 = parsed("c08_multi_plans", plan_candidate=1)
    assert r1.choice.candidate.number == 1
    s1 = r1.scene.to_dict()
    assert len(s1["rooms"]) == 1
    assert Polygon(s1["rooms"][0]["outline"]).area == pytest.approx(12_000_000, rel=1e-3)


def test_at12_c09_no_sheet_uses_largest() -> None:
    """AT-12 c09: 평면도 시트 없음 → 가장 큰 후보 + PLAN-080."""
    r = parsed("c09_no_sheet")
    exp = expected("c09_no_sheet")
    assert len(r.choice.candidates) == exp["candidates"]
    assert r.choice.candidate.number == exp["selected_candidate"]
    s = r.scene.to_dict()
    assert "PLAN-080" in _codes(s)
    assert s["rooms"][0]["name"] == "방"  # 모형 공간 문자
    assert r.name_sources["R-001"] == "model_text"


def _core(s: dict) -> dict:
    return {k: s[k] for k in ("walls", "openings", "rooms", "cameras")}


def test_at14_c12_noise_ignored() -> None:
    """AT-14 c12: c02 + 잡음 레이어 → 결과가 c02와 같고, 도형 많은 모르는 레이어에 PLAN-091."""
    a, b = _scene("c02_two_rooms"), _scene("c12_noise")
    assert _core(a) == _core(b)
    assert "PLAN-091" in _codes(b) and "PLAN-091" not in _codes(a)
    assert sorted(c for c in _codes(b) if c != "PLAN-091") == sorted(_codes(a))


LAYER_VARIANTS = [
    {"wall": "A wall", "partition": "i wall", "door": "i door", "window": "A win"},
    {"wall": "  WALL ", "partition": "목공", "door": "f-door", "window": "WID"},
    {"wall": "A  Wall", "partition": "I WALL", "door": "A DOOR", "window": "a win"},
]


@pytest.mark.parametrize("names", LAYER_VARIANTS, ids=["table_names", "case_space", "mixed"])
def test_at15_layer_name_variants(names: dict, tmp_path: Path, settings, layer_map) -> None:
    """AT-15 c02 레이어를 레이어 표 이름과 대소문자·공백 변형으로 바꿔도 결과가 같음."""
    from make_test_dxf import build_case

    path, _ = build_case("c02_two_rooms", tmp_path, layer_names=names)
    s = parse_drawing([path], settings, layer_map, project_id="test").scene.to_dict()
    assert _core(s) == _core(_scene("c02_two_rooms"))


def test_at16_same_file_same_ids() -> None:
    """AT-16 같은 파일을 두 번 해석하면 parsed_at(과 리비전 시각)만 다름."""
    from interior3d.common.settings import load_settings
    from interior3d.plan_parser import LayerMap

    from .conftest import ROOT

    kw = {"project_id": "test"}
    a = parse_drawing(
        [SYN / "dxf" / "c02_two_rooms.dxf"], load_settings(home=ROOT, env={}), LayerMap.load(), **kw
    )
    time.sleep(1.1)
    b = parse_drawing(
        [SYN / "dxf" / "c02_two_rooms.dxf"], load_settings(home=ROOT, env={}), LayerMap.load(), **kw
    )
    da, db = a.scene.to_dict(), b.scene.to_dict()
    assert da["source"]["parsed_at"] != db["source"]["parsed_at"]
    for d in (da, db):
        d["source"].pop("parsed_at")
        d["revision"].pop("created_at")
    assert json.dumps(da, sort_keys=True) == json.dumps(db, sort_keys=True)


def test_at18_week1_cases_fast() -> None:
    """AT-18(일부) 1주차 합성 도면 전체 해석 시간 20초 이내."""
    parsed.cache_clear()
    t0 = time.perf_counter()
    for case in WEEK1_CASES:
        parsed(case)
    assert time.perf_counter() - t0 < 20
