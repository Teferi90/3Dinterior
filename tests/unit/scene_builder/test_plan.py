"""④ 계획 층 AT-1~7 (docs/modules/04-scene-assembler.md 8장)."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest
from shapely.geometry import Polygon

from interior3d.scene_builder import runner
from interior3d.scene_builder.plan import PlanError, build_plan, camera_transform

EXAMPLES = Path(__file__).resolve().parents[3] / "schemas" / "examples"


def _example(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def _bbox(verts: list) -> tuple[list[float], list[float]]:
    return [min(v[i] for v in verts) for i in range(3)], [max(v[i] for v in verts) for i in range(3)]


def test_at1_single_room_counts_and_units() -> None:
    """AT-1 벽 4, 바닥 1, 천장 1, 개구부 2, 단위 m (W-001 길이 4.3m)."""
    plan = build_plan(_example("01-single-room.json"))
    by = {}
    for x in plan.meshes:
        by.setdefault(x.collection, []).append(x.name)
    assert len(by["Walls"]) == 4
    assert [n for n in by["Rooms"] if n.endswith("_floor")] == ["R-001_floor"]
    assert [n for n in by["Rooms"] if n.endswith("_ceiling")] == ["R-001_ceiling"]
    assert sorted(by["Openings"]) == ["D-001", "WIN-001"] and len(plan.cutters) == 2
    lo, hi = _bbox(plan.mesh("W-001").verts)
    assert hi[0] - lo[0] == pytest.approx(4.3, abs=0.001)
    assert hi[2] == pytest.approx(2.4, abs=0.001)


def test_at2_cutter_matches_opening() -> None:
    """AT-2 개구부 빼기 상자의 크기·위치·회전이 장면 명세와 ±1mm."""
    scene = _example("02-living-kitchen.json")
    plan = build_plan(scene)
    walls = {w["id"]: w for w in scene["walls"]}
    for o in scene["openings"]:
        c = next(c for c in plan.cutters if c.opening_id == o["id"])
        assert c.center[0] == pytest.approx(o["center"][0] / 1000, abs=0.001)
        assert c.center[1] == pytest.approx(o["center"][1] / 1000, abs=0.001)
        assert c.center[2] == pytest.approx((o["sill_height"] + o["head_height"]) / 2000, abs=0.001)
        assert c.size[0] == pytest.approx(o["width"] / 1000, abs=0.001)
        assert c.size[2] == pytest.approx((o["head_height"] - o["sill_height"]) / 1000, abs=0.001)
        xs = [p[0] for p in walls[o["wall_id"]]["outline"]]
        ys = [p[1] for p in walls[o["wall_id"]]["outline"]]
        thickness = (max(ys) - min(ys)) if o["rotation"] % 180 == 0 else (max(xs) - min(xs))
        assert c.size[1] == pytest.approx((thickness + 20) / 1000, abs=0.001)
        assert c.rotation_z == pytest.approx(o["rotation"], abs=0.01)
        assert o["wall_id"] in c.targets


def test_at3_base_cabinet_doors_and_top() -> None:
    """AT-3 B-001(하부장): 문짝 4개, 폭 합 + 틈 = 전체 폭 ±1mm, 상판 높이 = 850+20mm."""
    plan = build_plan(_example("02-living-kitchen.json"))
    b = plan.mesh("B-001")
    doors = [p for p in b.props["parts"] if p["part"] == "door"]
    assert len(doors) == 4
    total = sum(d["width"] for d in doors) + b.props["door_gap"] * (len(doors) - 1)
    assert total == pytest.approx(2400, abs=1)
    top = next(p for p in b.props["parts"] if p["part"] == "countertop")
    assert top["top"] == pytest.approx(870, abs=1)
    lo, hi = _bbox(b.verts)
    assert hi[2] == pytest.approx(0.87, abs=0.001)


def test_at4_coffered_ceiling_heights() -> None:
    """AT-4 R-001 천장: 우물 부분 Z = 2.5m, 나머지 2.35m."""
    scene = _example("02-living-kitchen.json")
    plan = build_plan(scene)
    ceil = plan.mesh("R-001_ceiling")
    zone = scene["rooms"][0]["ceiling_zones"][0]["outline"]
    zx = (min(p[0] for p in zone) / 1000, max(p[0] for p in zone) / 1000)
    zy = (min(p[1] for p in zone) / 1000, max(p[1] for p in zone) / 1000)
    inside_top = outside = 0
    for f in ceil.faces:
        pts = [ceil.verts[i] for i in f]
        zs = {round(p[2], 3) for p in pts}
        if len(zs) > 1:
            continue  # 우물 옆면
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        z = zs.pop()
        if zx[0] < cx < zx[1] and zy[0] < cy < zy[1]:
            assert z == pytest.approx(2.5, abs=0.001)
            inside_top += 1
        else:
            assert z == pytest.approx(2.35, abs=0.001)
            outside += 1
    assert inside_top and outside
    assert any(len({round(ceil.verts[i][2], 3) for i in f}) == 2 for f in ceil.faces)  # 옆면 있음


def test_at5_wall_finish_priority() -> None:
    """AT-5 W-005의 R-001 쪽 면 = WL-STONE-02, R-002 쪽 면 = #F2EFE9."""
    plan = build_plan(_example("02-living-kitchen.json"))
    w = plan.mesh("W-005")
    assert w.props["face_finish_by_room"] == {"R-001": "WL-STONE-02", "R-002": "#F2EFE9"}
    side = {}
    for f, mi in zip(w.faces, w.face_materials, strict=True):
        pts = [w.verts[i] for i in f]
        if len({round(p[2], 3) for p in pts}) == 2:
            xs = {round(p[0], 3) for p in pts}
            if len(xs) == 1:
                side[xs.pop()] = w.materials[mi]
    assert side[4.5] == "WL-STONE-02" and side[4.6] == "#F2EFE9"


def test_at6_plan_is_deterministic() -> None:
    """AT-6 같은 장면 두 번 계획 → 결과 완전히 같음."""
    scene = _example("02-living-kitchen.json")
    assert build_plan(scene).to_json() == build_plan(copy.deepcopy(scene)).to_json()


def test_at7_camera_vertical_correction() -> None:
    """AT-7 수직 보정: 카메라 회전 X = 90도, 목표점이 화면 안."""
    for cam in _example("02-living-kitchen.json")["cameras"]:
        c = camera_transform(cam)
        assert c.rotation[0] == pytest.approx(90.0) and c.rotation[1] == 0.0
        (px, py, pz), (tx, ty, tz) = cam["position"], cam["target"]
        yaw = math.radians(c.rotation[2] + 90)
        forward = (tx - px) * math.cos(yaw) + (ty - py) * math.sin(yaw)
        lateral = -(tx - px) * math.sin(yaw) + (ty - py) * math.cos(yaw)
        assert forward > 0
        # 센서 위 좌표(센서 폭 기준 비율). 시프트만큼 화면 중심이 옮겨짐
        u = c.lens_mm * lateral / forward / c.sensor_mm
        v = c.lens_mm * (tz - pz) / forward / c.sensor_mm - c.shift_y
        assert abs(u) < 0.5 and abs(v) < 0.5 * 9 / 16
        assert v == pytest.approx(0.0, abs=1e-4)
    tilted = dict(_example("02-living-kitchen.json")["cameras"][0], vertical_correction=False)
    c = camera_transform(tilted)
    assert c.rotation[0] != pytest.approx(90.0) and c.shift_y == 0.0


def test_semantic_failure_stops() -> None:
    """FR-4 의미 검사 실패면 조립하지 않음 (SCENE-001)."""
    scene = _example("01-single-room.json")
    scene["openings"][0]["wall_id"] = "W-999"
    with pytest.raises(PlanError):
        build_plan(scene)


def test_parsed_synthetic_scene_plans() -> None:
    """① 합성 도면 결과(c16: 우물천장·조명)가 계획 층을 통과."""
    from interior3d.common.settings import load_settings
    from interior3d.plan_parser.layer_map import LayerMap
    from interior3d.plan_parser.parser import parse_drawing

    root = EXAMPLES.parent.parent
    settings = load_settings(home=root, env={})
    layer_map = LayerMap.load(root / "config" / "layer-map.example.toml")
    dxf = Path(__file__).resolve().parents[3] / "testdata" / "synthetic" / "dxf" / "c16_ceiling_lights.dxf"
    scene = parse_drawing([dxf], settings, layer_map, project_id="test").scene.to_dict()
    plan = build_plan(scene)
    assert {x.name for x in plan.meshes} >= {w["id"] for w in scene["walls"]}
    lamps = [x for x in plan.lights if x.name.startswith("L-")]
    assert len(lamps) == len(scene["lights"])
    zs = {
        round(plan.mesh("R-001_ceiling").verts[i][2], 3) for f in plan.mesh("R-001_ceiling").faces for i in f
    }
    assert zs == {2.4, 2.55}


def test_blender_command_order(tmp_path: Path) -> None:
    """Blender 찾기: BLENDER_BIN > BLENDER_PYTHON, 둘 다 없으면 한국어 오류."""
    cmd = runner.blender_command(None, {"BLENDER_BIN": "/opt/blender", "PATH": ""})
    assert cmd[0] == "/opt/blender" and "--background" in cmd and cmd[-1] == "--"
    cmd = runner.blender_command(None, {"BLENDER_PYTHON": "/opt/py", "PATH": ""})
    assert cmd == ["/opt/py", str(runner.MAIN)]
    if runner.shutil.which("blender") is None:
        with pytest.raises(runner.BlenderError):
            runner.blender_command(None, {"PATH": ""})


def test_blender_found_in_windows_default_folder(tmp_path: Path) -> None:
    """설정이 없어도 Windows 기본 설치 위치(ProgramFiles)의 Blender 5.2를 찾음."""
    for ver in ("Blender 4.5", "Blender 5.2", "Blender 5.3"):
        exe = tmp_path / "Blender Foundation" / ver / "blender.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
    found = runner.default_blender({"ProgramFiles": str(tmp_path)})
    assert found is not None and Path(found).parent.name == "Blender 5.2"
    assert runner.default_blender({}) is None


# --- 3주차: 라이브러리 가구·마감재 -------------------------------------------------------


def _with_library(tmp_path: Path):
    from ..asset_helpers import add_example, add_furniture, make_library

    lib = make_library(tmp_path)
    for code in ("SOFA-A01", "FL-OAK-01", "PT-WHITE-01"):
        add_example(lib, code, tmp_path / "in")
    add_furniture(lib, tmp_path, "TABLE-C02", (1200, 600, 400), category="table")
    return lib, add_furniture


def _codes(plan, code: str) -> list[str]:
    return [w["ref"] for w in plan.warnings if w["code"] == code]


def test_at17_missing_or_draft_asset(tmp_path: Path) -> None:
    """AT-17 없는 코드 → 회색 상자 + SCENE-010. 검수 대기는 미리보기에서만 사용."""
    lib, add = _with_library(tmp_path)
    scene = _example("02-living-kitchen.json")
    scene["furniture"][2]["size"] = [1600, 900, 720]
    plan = build_plan(scene, library=lib, mode="final")
    assert [a.name for a in plan.assets] == ["F-001", "F-002"] and _codes(plan, "SCENE-010") == ["F-003"]
    box = plan.mesh("F-003")
    lo, hi = _bbox(box.verts)
    assert [b - a for a, b in zip(lo, hi, strict=True)] == pytest.approx([1.6, 0.9, 0.72])
    add(lib, tmp_path, "DTABLE-B01", (1500, 800, 720), category="dining_table", approve=False)
    assert _codes(build_plan(scene, library=lib, mode="final"), "SCENE-010") == ["F-003"]
    preview = build_plan(scene, library=lib, mode="preview")
    assert _codes(preview, "SCENE-010") == [] and preview.assets[2].size == (1.5, 0.8, 0.72)
    assert preview.assets[0].file.endswith("model_lowpoly.glb")
    assert plan.assets[0].file.endswith("model.glb")
    del scene["furniture"][0]["asset_code"]
    scene["furniture"][0].pop("variant")
    assert "F-001" in _codes(build_plan(scene, library=lib, mode="final"), "SCENE-010")
    assert build_plan(scene).warnings == []  # 라이브러리 없이 조립할 때는 조용히 회색 상자


def test_library_finishes(tmp_path: Path) -> None:
    """FR-16·17 마감재 이미지·무늬 크기, 페인트 색. 없는 코드는 SCENE-011."""
    lib, _ = _with_library(tmp_path)
    plan = build_plan(_example("02-living-kitchen.json"), library=lib, mode="final")
    oak = plan.materials["FL-OAK-01"]
    assert oak.tile_m == (0.19, 1.2) and set(oak.textures) == {"basecolor", "normal", "roughness"}
    white = plan.materials["PT-WHITE-01"]
    assert white.color_hex == "#F5F4F0" and white.roughness == 0.8 and not white.textures
    assert plan.materials["#F2EFE9"].kind == "color"
    assert set(_codes(plan, "SCENE-011")) == {"TL-PORC-01", "WL-STONE-02", "FM-WHITE-01", "FM-STONE-03"}


def test_variant_and_ceiling_mount(tmp_path: Path) -> None:
    """FR-14 기본 색상은 그대로, 다른 색상만 재질 변경. FR-15b 천장형은 에셋 높이로 천장에 붙임."""
    lib, add = _with_library(tmp_path)
    base = build_plan(_example("02-living-kitchen.json"), library=lib).assets[0]
    assert base.variant == "beige" and base.color_hex is None
    dark = build_plan(_example("03-living-kitchen-rev2.json"), library=lib).assets[0]
    assert (dark.material_slot, dark.color_hex) == ("fabric", "#3C3C3E")
    add(lib, tmp_path, "APPL-A01", (950, 950, 250), category="appliance")
    scene = _example("02-living-kitchen.json")
    scene["furniture"][1].update(asset_code="APPL-A01", mount="ceiling")
    item = next(a for a in build_plan(scene, library=lib).assets if a.name == "F-002")
    assert item.location[2] == pytest.approx(scene["rooms"][0]["ceiling_height"] / 1000 - 0.25)


def _furnished(items: list[dict]) -> list[str]:
    """예시 02의 거실(벽 안쪽 0~4500 × 0~)에 가구만 바꿔 넣고 SCENE-020 대상을 돌려준다."""
    scene = _example("02-living-kitchen.json")
    scene["furniture"] = [
        {"id": f"F-{i:03d}", "rotation": 0, "room_id": "R-001", **x} for i, x in enumerate(items, start=1)
    ]
    return _codes(build_plan(scene), "SCENE-020")


def test_at18_overlap() -> None:
    """AT-18 겹친 가구 → SCENE-020 1건. 50mm까지는 허용, 벽 겹침도 경고, 식탁 밑 의자는 정상."""

    def box(x: float, y: float, size: tuple = (1000, 1000, 700), label: str = "가구", **kw) -> dict:
        return {"position": [x, y, 0], "size": list(size), "label": label, **kw}

    assert _furnished([box(1000, 1000), box(1900, 1000)]) == ["F-001"]
    assert _furnished([box(1000, 1000), box(1955, 1000)]) == []
    assert _furnished([box(1000, 1000), box(2300, 1000)]) == []
    assert _furnished([box(400, 1500)]) == ["F-001"]  # 왼쪽 벽에 100mm
    assert _furnished([box(460, 1500)]) == []
    assert _furnished([box(1500, 1500, label="식탁"), box(1500, 900, (450, 450, 800), "의자")]) == []
    lifted = box(1000, 1000, (400, 400, 300), "선반")
    lifted["position"][2] = 1500
    assert _furnished([box(1000, 1000), lifted]) == []
    assert _furnished([box(1500, 1500), box(1500, 1500, (30, 600, 700), "액자")]) == ["F-001"]
    assert _furnished([box(2000, 2000, (2000, 200, 700)), box(2000, 2000, (2000, 200, 700), rotation=90)])


def test_lighting_presets_plan() -> None:
    """FR-19 프리셋마다 해 1 + 바깥 창 + 실 조명. 해는 가장 큰 바깥 창으로 들어온다."""
    scene = _example("02-living-kitchen.json")
    windows = [o for o in scene["openings"] if o["type"] == "window"]
    seen = set()
    for preset in ("day", "evening", "warm", "cool"):
        scene["render"]["lighting_preset"] = preset
        plan = build_plan(scene)
        assert len(plan.lights) == 1 + len(windows) + len(scene["rooms"])
        seen.add(json.dumps(plan.lighting, sort_keys=True))
        sun = plan.lights[0]
        heading = math.radians(90 + sun.rotation[2])  # 햇빛이 나아가는 방향
        # 가장 큰 창 WIN-001은 위쪽(+Y) 바깥벽에 있으므로 햇빛은 아래(-Y)로 들어온다
        assert sun.kind == "sun" and math.sin(heading) < -0.3
    assert len(seen) == 4


def test_interior_window_has_no_daylight() -> None:
    """실과 실 사이의 창(거실↔발코니)에는 햇빛 광원을 두지 않음."""
    scene = _example("02-living-kitchen.json")
    win = next(o for o in scene["openings"] if o["id"] == "WIN-001")
    x, y = win["center"]
    balcony = dict(scene["rooms"][0], id="R-003", name="발코니", ceiling_zones=[])
    balcony["outline"] = [
        [x - 1500, y + 120],
        [x + 1500, y + 120],
        [x + 1500, y + 1400],
        [x - 1500, y + 1400],
    ]
    scene["rooms"].append(balcony)
    names = {light.name for light in build_plan(scene).lights}
    assert "WIN-001_light" not in names and "WIN-002_light" in names


def test_scene021_camera_position() -> None:
    """SCENE-021 벽 안·실 밖 시점 경고, 정상 시점은 경고 없음."""
    scene = _example("02-living-kitchen.json")
    assert not [w for w in build_plan(scene).warnings if w["code"] == "SCENE-021"]
    wall = scene["walls"][0]["outline"]
    scene["cameras"][0]["position"][:2] = [sum(p[i] for p in wall) / len(wall) for i in (0, 1)]
    scene["cameras"][1]["position"][:2] = [-9000, -9000]
    found = [w for w in build_plan(scene).warnings if w["code"] == "SCENE-021"]
    assert [w["ref"] for w in found] == ["CAM-01", "CAM-02"]
    assert "벽 안" in found[0]["message_ko"] and "실 밖" in found[1]["message_ko"]


def test_rooms_without_lamps_get_default_light() -> None:
    """FR-15c 도면 조명이 있는 실은 최소 밝기까지 올리고, 없는 실에는 기본 광원을 둔다."""
    scene = _example("02-living-kitchen.json")
    scene["lights"] = [{"id": "L-001", "kind": "downlight", "position": [2000, 2000, 2350]}]
    by = {x.name: x for x in build_plan(scene).lights}
    assert "L-001" in by and "R-001_light" not in by and "R-002_light" in by
    per_m2 = {
        rid: by[name].energy_w / (Polygon(r["outline"]).area / 1e6)
        for r in scene["rooms"]
        for rid, name in (("R-001", "L-001"), ("R-002", "R-002_light"))
        if r["id"] == rid
    }
    assert per_m2["R-001"] == pytest.approx(per_m2["R-002"], rel=0.01)


def test_scene021_camera_inside_cabinet() -> None:
    """SCENE-021 눈높이보다 높은 붙박이 안에 있는 시점도 경고."""
    scene = _example("02-living-kitchen.json")
    b = scene["builtins"][0]
    b["bottom"], b["height"] = 0, 2300
    c = Polygon(b["outline"]).centroid
    scene["cameras"][0]["position"][:2] = [c.x, c.y]
    found = [w for w in build_plan(scene).warnings if w["code"] == "SCENE-021"]
    assert [w["ref"] for w in found] == ["CAM-01"] and b["id"] in found[0]["message_ko"]


def test_shell_covers_rooms_and_walls() -> None:
    """실과 벽 사이 틈으로 빛이 새지 않게 막는 면: 천장보다 위, 바닥보다 아래, 집 전체 크기."""
    scene = _example("02-living-kitchen.json")
    plan = build_plan(scene)
    top, bottom = _bbox(plan.mesh("SHELL-TOP").verts), _bbox(plan.mesh("SHELL-BOTTOM").verts)
    assert top[0][2] > 2.5 and bottom[1][2] < 0
    xs = [p[0] / 1000 for w in scene["walls"] for p in w["outline"]]
    assert top[0][0] == pytest.approx(min(xs)) and top[1][0] == pytest.approx(max(xs))


def test_day_lamps_lean_to_white_balance() -> None:
    """낮 프리셋은 도면 색온도(3000K)를 흰색 기준 쪽으로 당기고, 저녁은 그대로 쓴다."""
    data = _example("02-living-kitchen.json")
    data["lights"] = [
        {"id": "L-001", "kind": "downlight", "position": [1000, 1000, 2400], "color_temp_k": 3000}
    ]
    temps = {}
    for preset in ("day", "evening"):
        data["render"]["lighting_preset"] = preset
        temps[preset] = next(x.color_temp_k for x in build_plan(data).lights if x.name == "L-001")
    assert temps["evening"] == 3000 < temps["day"] < 4400


def _living_with_cove() -> dict:
    s = _example("02-living-kitchen.json")
    r = s["rooms"][0]
    ring = lambda a, b, c, d: [[a, b], [c, b], [c, d], [a, d]]  # noqa: E731
    r["ceiling_zones"] = [
        {"outline": ring(800, 800, 3700, 3700), "height": 2500, "height_source": "elevation"},
        {"outline": ring(500, 500, 4000, 4000), "height": 2300, "height_source": "elevation"},
    ]
    r["ceiling_parts"] = [
        {"outline": ring(800, 800, 3700, 900), "bottom": 2300, "top": 2320, "height_source": "elevation"}
    ]
    s["lights"] = [
        {
            "id": "L-001",
            "kind": "cove_light",
            "position": [2250, 850, 2340],
            "size_mm": [2900, 40],
            "rotation": 0,
            "room_id": "R-001",
        }
    ]
    return s


def test_nested_ceiling_zones_and_parts() -> None:
    """안쪽 우물은 바깥 내림천장에서 올라가고, 내림천장 면은 우물 자리를 비운다. 간접조명 단은 덩어리로 더해진다."""
    ceil = build_plan(_living_with_cove()).mesh("R-001_ceiling")
    area: dict[float, float] = {}
    sides = set()
    for f in ceil.faces:
        pts = [ceil.verts[i] for i in f]
        zs = sorted({round(p[2], 3) for p in pts})
        if len(zs) == 1:
            area[zs[0]] = area.get(zs[0], 0.0) + Polygon([p[:2] for p in pts]).area
        else:
            sides.add(tuple(zs))
    assert area[2.5] == pytest.approx(2.9**2, abs=0.01)
    assert area[2.3] == pytest.approx(3.5**2 - 2.9**2 + 2.9 * 0.1, abs=0.01)
    assert area[2.35] == pytest.approx(4.5**2 - 3.5**2, abs=0.01)
    assert sides == {(2.3, 2.5), (2.3, 2.35), (2.3, 2.32)}


def test_cove_light_shines_up() -> None:
    """간접조명은 위를 비추고, 실 바닥 밝기를 맡는 조명으로 세지 않는다."""
    lights = {li.name: li for li in build_plan(_living_with_cove()).lights}
    cove = lights["L-001"]
    assert cove.rotation == (180.0, 0.0, 0.0) and cove.location == (2.25, 0.85, 2.34) and cove.energy_w > 0
    assert "R-001_light" in lights
