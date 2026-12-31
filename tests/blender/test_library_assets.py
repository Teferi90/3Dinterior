"""④ 실행 층 AT-11, 12, 13, 17과 라이브러리 연결 (docs/modules/04-scene-assembler.md 8장)."""

from __future__ import annotations

import json
import math
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import bpy
import numpy as np
import trimesh
from mathutils import Vector
from PIL import Image

from interior3d.asset_gen import geometry
from interior3d.common.settings import load_settings
from interior3d.library import Library
from interior3d.scene_builder.blender import build as b
from interior3d.scene_builder.plan import build_plan

EXAMPLES = Path(__file__).resolve().parents[2] / "schemas" / "examples"
SOFA = (2200, 950, 820)
VARIANTS = [
    {"id": "beige", "name_ko": "베이지", "color_hex": "#D8CBB3", "material_slot": "fabric", "default": True},
    {"id": "charcoal", "name_ko": "차콜", "color_hex": "#3C3C3E", "material_slot": "fabric"},
]


def _scene(name: str = "02-living-kitchen.json") -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def _material(name: str, color: tuple[int, int, int], image: Image.Image | None = None):
    return trimesh.visual.material.PBRMaterial(
        name=name, baseColorFactor=[*color, 255], metallicFactor=0.0, baseColorTexture=image
    )


def _sofa_glb(path: Path, image: Image.Image | None = None) -> Path:
    """앉는 부분(fabric)과 등받이(wood) 두 조각. 등받이는 뒤(+Y)에 있어 앞뒤를 구별할 수 있다."""
    w, d, h = SOFA
    seat = trimesh.creation.box(extents=(w, d, h / 2))
    seat.apply_translation([0, 0, h / 4])
    uv = (seat.vertices[:, :2] / 1000) % 1.0
    seat.visual = trimesh.visual.TextureVisuals(uv=uv, material=_material("fabric", (216, 203, 179), image))
    back = trimesh.creation.box(extents=(w, 200, h / 2))
    back.apply_translation([0, d / 2 - 100, h * 0.75])
    back.visual = trimesh.visual.TextureVisuals(material=_material("wood", (90, 60, 40)))
    return geometry.save_glb([seat, back], path)


@contextmanager
def _library(image: Image.Image | None = None) -> Iterator[tuple[Library, Path]]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        lib = Library.from_settings(load_settings(home=root, env={}))
        glb = _sofa_glb(root / "sofa.glb", image)
        asset = {
            "code": "SOFA-A01",
            "kind": "furniture",
            "name_ko": "소파",
            "category": "sofa",
            "dimensions": dict(zip(("width", "depth", "height"), SOFA, strict=True)),
            "variants": VARIANTS,
        }
        lib.add_draft(asset, {"model": glb})
        lib.approve("SOFA-A01", by="t")
        yield lib, root


def _build(scene: dict, lib: Library) -> dict:
    return b.build(json.loads(build_plan(scene, library=lib, mode="final").to_json()))


def _base_color(mat: bpy.types.Material) -> tuple[float, ...]:
    return tuple(b._principled(mat).inputs["Base Color"].default_value)[:3]


def _close(a, e, tol: float) -> None:
    assert all(abs(x - y) <= tol for x, y in zip(a, e, strict=True)), f"{tuple(a)} != {tuple(e)} (±{tol})"


def test_at11_furniture_placement() -> None:
    """AT-11 위치 ±1mm·회전 ±0.1도, 크기 = 라이브러리 치수 ±1mm, 같은 코드 2회면 메시 1개 공유."""
    scene = _scene()
    f = scene["furniture"][0]
    f["rotation"] = 180
    scene["furniture"].append({**f, "id": "F-010", "position": [2250, 3500, 0], "rotation": 90})
    with _library() as (lib, _):
        _build(scene, lib)
    one, two = bpy.data.objects["F-001"], bpy.data.objects["F-010"]
    assert one.data is two.data and one.data.users == 2
    _close(one.location, [v / 1000 for v in f["position"]], 0.001)
    assert abs(math.degrees(one.rotation_euler.z) - 180) < 0.1
    corners = [Vector(c) for c in one.bound_box]
    lo = [min(c[i] for c in corners) for i in range(3)]
    hi = [max(c[i] for c in corners) for i in range(3)]
    _close([y - x for x, y in zip(lo, hi, strict=True)], [v / 1000 for v in SOFA], 0.001)
    _close([lo[0] + hi[0], lo[1] + hi[1], lo[2]], [0, 0, 0], 0.001)
    # 등받이(높은 부분)는 뒤쪽 +Y에 있어야 정면이 -Y
    top = [v.co.y for v in one.data.vertices if v.co.z > 0.7]
    assert min(top) > 0.2
    assert [o.name for o in bpy.data.collections["Furniture"].objects].count("F-001") == 1
    names = {o.name for o in bpy.data.objects}
    assert not any(n.startswith("part_") for n in names), "가져오기용 임시 객체가 남음"


def test_at12_color_variant() -> None:
    """AT-12 fabric 재질만 charcoal 색으로, 원본 재질과 같은 메시를 쓰는 다른 가구는 그대로."""
    scene = _scene("03-living-kitchen-rev2.json")
    f = scene["furniture"][0]
    scene["furniture"].append({**f, "id": "F-010", "variant": "beige", "position": [2250, 3500, 0]})
    with _library() as (lib, _):
        _build(scene, lib)
    dark, light = bpy.data.objects["F-001"], bpy.data.objects["F-010"]
    assert dark.data is light.data
    by_slot = {s.material["slot"]: s.material for s in dark.material_slots}
    original = {s.material["slot"]: s.material for s in light.material_slots}
    _close(_base_color(by_slot["fabric"]), b.hex_to_linear("#3C3C3E")[:3], 0.002)
    assert by_slot["wood"] is original["wood"] and by_slot["fabric"] is not original["fabric"]
    # glTF의 기본색 배수는 선형값: 원본은 파일에 적힌 값 그대로
    _close(_base_color(original["fabric"]), [v / 255 for v in (216, 203, 179)], 0.005)


def test_at12b_textured_variant_keeps_grain() -> None:
    """FR-14 무늬 이미지가 있는 재질도 색이 바뀌고, 결을 살리기 위해 원래 이미지는 계속 연결됨."""
    img = Image.effect_noise((64, 64), 40).convert("RGB")
    with _library(img) as (lib, _):
        _build(_scene("03-living-kitchen-rev2.json"), lib)
    mats = {s.material["slot"]: s.material for s in bpy.data.objects["F-001"].material_slots}
    mat = mats["fabric"]
    assert b._principled(mat).inputs["Base Color"].is_linked and b._base_image(mat) is not None
    # 미리보기는 활성 이미지 노드를 그리므로, 비어 있어야 바뀐 색으로 보인다
    assert mat.node_tree.nodes.active.type == "TEX_IMAGE" and mat.node_tree.nodes.active.image is None
    _close(mat.diffuse_color[:3], b.hex_to_linear("#3C3C3E")[:3], 0.002)


def _add_tile(lib: Library, root: Path) -> None:
    """왼쪽 절반 검정, 오른쪽 절반 흰색인 600×600 타일."""
    a = np.zeros((128, 128, 3), dtype=np.uint8)
    a[:, 64:] = 255
    Image.fromarray(a).save(root / "tile.png")
    asset = {
        "code": "TL-TEST-01",
        "kind": "finish",
        "name_ko": "시험 타일",
        "category": "tile",
        "finish": {"tile_width": 600, "tile_height": 600, "gloss": "matte"},
    }
    lib.add_draft(asset, {"basecolor": root / "tile.png"})
    lib.approve("TL-TEST-01", by="t")


def _edges(row: np.ndarray) -> list[float]:
    """밝기 0.5를 지나는 위치 (픽셀, 소수)."""
    out = []
    for i in range(len(row) - 1):
        p, q = row[i] - 0.5, row[i + 1] - 0.5
        if p * q < 0:
            out.append(i + abs(p) / (abs(p) + abs(q)))
    return out


def test_at13_tile_scale() -> None:
    """AT-13 600mm 타일을 깐 바닥 1m×1m를 위에서 64px로 렌더 → 반복 주기 38.4px ±5%."""
    scene = _scene("01-single-room.json")
    scene["rooms"][0]["finishes"]["floor"] = "TL-TEST-01"
    with _library() as (lib, root):
        _add_tile(lib, root)
        _build(scene, lib)
        s = bpy.context.scene
        for ob in bpy.data.objects:
            ob.hide_render = ob.name != "R-001_floor"
        cx = sum(p[0] for p in scene["rooms"][0]["outline"]) / len(scene["rooms"][0]["outline"]) / 1000
        cy = sum(p[1] for p in scene["rooms"][0]["outline"]) / len(scene["rooms"][0]["outline"]) / 1000
        cam = bpy.data.objects.new("top", bpy.data.cameras.new("top"))
        cam.data.type, cam.data.ortho_scale, cam.location = "ORTHO", 1.0, (cx, cy, 2.0)
        s.collection.objects.link(cam)
        s.camera = cam
        s.render.engine = "BLENDER_WORKBENCH"
        s.display.shading.light, s.display.shading.color_type = "FLAT", "TEXTURE"
        s.view_settings.view_transform = "Standard"
        s.render.resolution_x = s.render.resolution_y = 64
        s.render.filepath = str(root / "floor.png")
        bpy.ops.render.render(write_still=True)
        row = np.asarray(Image.open(root / "floor.png").convert("L"), dtype=float)[32] / 255
    e = _edges(row)
    assert len(e) >= 3, e
    assert abs((e[2] - e[0]) - 38.4) <= 38.4 * 0.05, e


def test_wall_tile_uv() -> None:
    """FR-16 벽에 깐 무늬: 세로 UV가 높이/무늬 세로 크기와 같음."""
    scene = _scene("01-single-room.json")
    scene["rooms"][0]["finishes"]["wall"] = "TL-TEST-01"
    with _library() as (lib, root):
        _add_tile(lib, root)
        _build(scene, lib)
    me = bpy.data.objects["W-001"].data
    idx = me.materials.find("TL-TEST-01")
    uv = me.uv_layers["UVMap"].data
    loops = [li for p in me.polygons if p.material_index == idx for li in p.loop_indices]
    assert loops
    for li in loops:
        assert abs(uv[li].uv.y - me.vertices[me.loops[li].vertex_index].co.z / 0.6) < 1e-4
    us = [uv[li].uv.x for li in loops]
    xs = [me.vertices[me.loops[li].vertex_index].co.x for li in loops]
    assert abs((max(us) - min(us)) - (max(xs) - min(xs)) / 0.6) < 1e-3


def test_at17_missing_asset_continues() -> None:
    """AT-17 라이브러리에 없는 가구 코드 → 회색 상자 + SCENE-010, 조립은 계속."""
    with _library() as (lib, _):
        plan = build_plan(_scene(), library=lib, mode="final")
        b.build(json.loads(plan.to_json()))
    assert {w["ref"] for w in plan.warnings if w["code"] == "SCENE-010"} == {"F-002", "F-003"}
    assert bpy.data.objects["F-002"]["placeholder"] and "F-001" in bpy.data.objects


def test_at16_relative_library_images() -> None:
    """FR-23 마감재 이미지가 .blend 기준 상대 경로로 연결되고, 다시 열면 그 파일을 찾음."""
    scene = _scene("01-single-room.json")
    scene["rooms"][0]["finishes"]["floor"] = "TL-TEST-01"
    with _library(Image.new("RGB", (8, 8), (200, 10, 10))) as (lib, root):
        _add_tile(lib, root)
        _build(scene, lib)
        path = root / "projects" / "p1" / "blend" / "rev-0000.blend"
        path.parent.mkdir(parents=True)
        b.save_blend(str(path))
        assert b.absolute_paths() == []
        b.open_blend(str(path))
        img = next(i for i in bpy.data.images if "basecolor" in i.filepath)
        assert img.filepath.startswith("//")
        assert (
            Path(bpy.path.abspath(img.filepath)).resolve()
            == lib.get("TL-TEST-01").file("basecolor").resolve()
        )
