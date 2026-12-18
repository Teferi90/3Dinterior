"""① 도면 해석기 2주차: 입면 (AT-7), 천장고 문자 (AT-8), 문 종류 (AT-9), 가구 (AT-10), 경고 (AT-13),
다시 해석 (AT-16 둘째), 시간 (AT-18), 붙박이 (AT-19), 바닥 무늬 (AT-20), 도배마감 (AT-21), 천장·조명 (AT-22),
입면 시트 제목의 실 이름 (AT-23)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon

from interior3d.common.scene_model import schema_errors, validate_semantics
from interior3d.plan_parser import parse_drawing

from .conftest import SYN, expected, parsed

ALL_CASES = sorted(p.stem for p in (SYN / "dxf").glob("c*.dxf"))


def _scene(case: str) -> dict:
    return parsed(case).scene.to_dict()


def _codes(scene: dict, levels: tuple[str, ...] = ("info", "warn", "error")) -> list[str]:
    return [w["code"] for w in scene["warnings"] if w["level"] in levels]


def _wall_at(scene: dict, p: list[float]) -> str:
    hits = [w["id"] for w in scene["walls"] if Polygon(w["outline"]).buffer(0.5).contains(Point(p))]
    assert len(hits) == 1, (p, hits)
    return hits[0]


def _room_at(scene: dict, p: list[float]) -> dict:
    return next(r for r in scene["rooms"] if Polygon(r["outline"]).contains(Point(p)))


def _near(items: list[dict], p: list[float], key: str = "position", tol: float = 1.0) -> dict:
    found = [it for it in items if abs(it[key][0] - p[0]) <= tol and abs(it[key][1] - p[1]) <= tol]
    assert len(found) == 1, (p, [it[key] for it in items])
    return found[0]


def test_at01_all_cases_valid() -> None:
    """AT-1 c01~c17 모두 해석 결과가 scene.schema.json과 validate_semantics를 통과."""
    assert len(ALL_CASES) == 17
    for case in ALL_CASES:
        s = _scene(case)
        assert schema_errors(s) == [], case
        assert validate_semantics(s) == [], case


def test_at07_c04_elevations() -> None:
    """AT-7 c04: 천장고 2350·창대 400이 입면도 출처, 입면 4개 모두 matched, wall_ids가 골든 값."""
    s, exp = _scene("c04_with_elevation"), expected("c04_with_elevation")
    room = s["rooms"][0]
    assert (room["ceiling_height"], room["ceiling_source"]) == (exp["ceiling_height"], "elevation")
    win = next(o for o in s["openings"] if o["type"] == "window")
    door = next(o for o in s["openings"] if o["type"] == "door")
    assert (win["sill_height"], win["head_height"], win["height_source"]) == (400, 2100, "elevation")
    assert (door["head_height"], door["height_source"]) == (exp["door"]["head_height"], "elevation")
    assert len(s["elevations"]) == 4 and all(e["matched"] for e in s["elevations"])
    for g in exp["elevations"]:
        e = next(e for e in s["elevations"] if e["face"] == g["face"])
        assert e["view_direction"] == pytest.approx(g["view_direction"])
        assert e["wall_ids"] == [_wall_at(s, g["wall_point"])]
        assert e["matched_by"] == "viewport" and e["room_id"] == room["id"]
        assert e["floor_to_ceiling"] == pytest.approx(2350)
    assert all(w["height"] == 2350 and w["height_source"] == "elevation" for w in s["walls"])
    assert "PLAN-040" not in _codes(s) and "PLAN-042" not in _codes(s)


def test_at08_c05_ceiling_text() -> None:
    """AT-8 c05(입면 없음, `ch: 2440`): 모든 실 천장고 2440 plan 출처, PLAN-040."""
    s = _scene("c05_ch_text")
    assert len(s["rooms"]) == 2
    assert all((r["ceiling_height"], r["ceiling_source"]) == (2440, "plan") for r in s["rooms"])
    assert "PLAN-040" in _codes(s)


def test_at09_c06_door_kinds() -> None:
    """AT-9 c06: 양개문 swing double, 미닫이 sliding + PLAN-012."""
    s = _scene("c06_doors")
    doors = {o["swing"]: o for o in s["openings"] if o["type"] == "door"}
    assert set(doors) == {"double", "sliding"}
    assert doors["double"]["width"] == pytest.approx(1600, abs=1)
    assert doors["sliding"]["width"] == pytest.approx(900, abs=1)
    assert "PLAN-012" in _codes(s)


def test_at10_c07_furniture() -> None:
    """AT-10 c07: 가구 7개, 책장 size [2370, 285, 2000], 의자 4개 위치 ±1mm, 문자 없는 상자 PLAN-052,
    에어컨 label `에어컨 4way`."""
    s, exp = _scene("c07_furniture"), expected("c07_furniture")["furniture"]
    f = s["furniture"]
    assert len(f) == exp["count"] == 7
    shelf = _near(f, exp["bookshelf"]["center"])
    assert shelf["label"] == "책장" and shelf["size"] == exp["bookshelf"]["size"]
    assert shelf["size_source"] == "plan"
    for c in exp["chairs"]:
        ch = _near(f, c)
        assert ch["label"] == "CHAIR-A1" and ch["size"][:2] == [450, 450]
    box = _near(f, exp["box"]["center"])
    assert "label" not in box and sorted(box["size"][:2]) == sorted(exp["box"]["size"])
    assert [w["code"] for w in s["warnings"]].count("PLAN-052") == 1
    ac = _near(f, exp["aircon"]["center"])
    assert ac["label"] == exp["aircon"]["label"] and ac["mount"] == "ceiling"
    assert all(x.get("room_id") == "R-001" for x in f)


def test_at13_c11_errors() -> None:
    """AT-13 c11: 경고·오류 수준 코드가 정확히 PLAN-001, 010, 020, 042 (정보 경고는 별도). 멈추지 않음."""
    s, exp = _scene("c11_errors"), expected("c11_errors")
    assert sorted(set(_codes(s, ("warn", "error")))) == sorted(exp["warnings"])
    assert s["elevations"][0]["matched"] is False


def _build(tmp: Path, part_x: float) -> Path:
    from make_test_dxf import case_c02_reparse

    path = tmp / f"c02_reparse_{int(part_x)}.dxf"
    case_c02_reparse(part_x=part_x).save(path)
    return path


def test_at16_reapply_after_redraw(tmp_path: Path, settings, layer_map) -> None:
    """AT-16(둘째) c02 리비전에 바닥 마감과 가구 코드를 바꾼 뒤, 가벽을 100mm 옮긴 도면을 다시 해석하면 둘 다 유지."""
    first = parse_drawing([_build(tmp_path, 3000)], settings, layer_map, project_id="test").scene.to_dict()
    room = next(r for r in first["rooms"] if r["name"] == "회의실")
    room["finishes"]["floor"] = "FL-OAK-01"
    shelf = next(f for f in first["furniture"] if f.get("label") == "책장")
    shelf["asset_code"] = "SHELF-A01"
    first["cameras"][0]["lens_mm"] = 24
    second = parse_drawing(
        [_build(tmp_path, 3100)], settings, layer_map, project_id="test", previous=first
    ).scene.to_dict()
    room2 = next(r for r in second["rooms"] if r["name"] == "회의실")
    assert room2["finishes"]["floor"] == "FL-OAK-01"
    assert Polygon(room2["outline"]).area > Polygon(room["outline"]).area  # 가벽이 옮겨진 새 도면
    shelf2 = next(f for f in second["furniture"] if f.get("label") == "책장")
    assert shelf2["asset_code"] == "SHELF-A01"
    assert second["cameras"][0]["lens_mm"] == 24
    other = next(r for r in second["rooms"] if r["name"] == "사무실")
    assert other["finishes"]["floor"] == "FL-DEFAULT"


def test_at18_all_cases_fast() -> None:
    """AT-18 c01~c17 전체 해석 시간 합계 20초 이내."""
    parsed.cache_clear()
    t0 = time.perf_counter()
    for case in ALL_CASES:
        parsed(case)
    assert time.perf_counter() - t0 < 20


def test_at19_c13_builtins() -> None:
    """AT-19 c13: 붙박이 4개 kind·symbol 골든, 숨은선 외곽 bottom 1450, 기호 없는 외곽은 이동 가구,
    Fur_B 숨은선 침대는 가구, `w595*h1927*d590` 가전 size = [595, 590, 1927]."""
    s, exp = _scene("c13_builtins"), expected("c13_builtins")
    assert len(s["builtins"]) == 4
    for g in exp["builtins"]:
        b = next(b for b in s["builtins"] if Polygon(b["outline"]).contains(Point(g["center"])))
        assert (b["kind"], b["symbol"], b["bottom"]) == (g["kind"], g["symbol"], g["bottom"])
        if "label" in g:
            assert b["label"] == g["label"]
    f = s["furniture"]
    assert len(f) == 3
    _near(f, exp["furniture"]["plain"]["center"])
    assert _near(f, exp["furniture"]["bed"]["center"])["label"] == "침대"
    fridge = _near(f, exp["furniture"]["fridge"]["center"])
    assert fridge["size"] == exp["furniture"]["fridge"]["size"] and fridge["label"] == "셰프컬렉션"


def test_at20_c14_floor_pattern() -> None:
    """AT-20 c14: 전체 줄눈 실 tile_mm [300, 600], 일부 실 `부분 타일`, 무늬 없는 실 메모 없음 + PLAN-070."""
    s, exp = _scene("c14_floor_pattern"), expected("c14_floor_pattern")
    for g in exp["floor"]:
        room = next(r for r in s["rooms"] if r["name"] == g["name"])
        notes = [n for n in room.get("finish_notes", []) if n["surface"] == "floor"]
        if g["label"] is None:
            assert notes == []
            assert any(w["code"] == "PLAN-070" and w.get("ref") == room["id"] for w in s["warnings"])
        else:
            assert notes[0]["label"] == g["label"] and notes[0]["tile_mm"] == g["tile_mm"]
            assert notes[0]["source"] == "floor_pattern"


def test_at21_c15_wallpaper() -> None:
    """AT-21 c15: 색 선 4개의 벽면 메모 wall_id·label 골든, 채움 실의 모든 벽면에 메모, 범례 없는 색 선 PLAN-072."""
    s, exp = _scene("c15_wallpaper"), expected("c15_wallpaper")
    by_name = {r["name"]: r for r in s["rooms"]}
    for g in exp["wall_notes"]:
        notes = by_name[g["room"]].get("finish_notes", [])
        wid = _wall_at(s, g["wall_point"])
        hit = [n for n in notes if n.get("wall_id") == wid and n["label"] == g["label"]]
        assert hit, (g, notes)
        assert hit[0]["color_hex"] == g["color_hex"] and hit[0]["source"] == "wallpaper_sheet"
    fill_room = by_name[exp["fill"]["room"]]
    room_walls = {
        w["id"]
        for w in s["walls"]
        if Polygon(w["outline"]).buffer(1).intersection(Polygon(fill_room["outline"]).exterior).length > 100
    }
    noted = {n["wall_id"] for n in fill_room["finish_notes"] if n["surface"] == "wall"}
    assert noted == room_walls
    assert "PLAN-072" in _codes(s)


def test_at22_c16_ceiling_and_lights() -> None:
    """AT-22 c16: `천장 h240` → 2400, 우물천장 1개 2550, 조명 5개 kind·schedule_code·color_temp_k 골든."""
    s, exp = _scene("c16_ceiling_lights"), expected("c16_ceiling_lights")
    room = s["rooms"][0]
    assert (room["ceiling_height"], room["ceiling_source"]) == (2400, "plan")
    zones = room["ceiling_zones"]
    assert len(zones) == 1 and zones[0]["height"] == exp["zones"][0]["height"]
    assert Polygon(zones[0]["outline"]).contains(Point(exp["zones"][0]["center"]))
    assert len(s["lights"]) == len(exp["lights"]) == 5
    for g in exp["lights"]:
        li = _near(s["lights"], g["center"])
        assert (li["kind"], li["schedule_code"], li["color_temp_k"]) == (
            g["kind"],
            g["schedule_code"],
            g["color_temp_k"],
        )
        assert li["position"][2] == g["z"]
    assert "PLAN-075" not in _codes(s)


def test_at23_c17_names_from_elevation_sheets() -> None:
    """AT-23 c17: 평면도 시트에 실 이름이 없고, 두 실 이름이 입면 시트 제목(도면틀 위 구분 이름)에서 옴."""
    r = parsed("c17_names_from_elevation")
    s, exp = r.scene.to_dict(), expected("c17_names_from_elevation")
    for g in exp["names"]:
        room = _room_at(s, g["inside"])
        assert room["name"] == g["name"]
        assert r.name_sources[room["id"]] == "elevation_sheet"
    assert "PLAN-020" not in _codes(s)
