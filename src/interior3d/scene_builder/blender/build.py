"""계획(JSON) → Blender 장면 (docs/modules/04-scene-assembler.md FR-2, FR-6, FR-20).

Blender 안에서만 돈다. 계획 층(`scene_builder/plan.py`)이 mm→m 변환과 모든 계산을 끝낸 값을 그대로 만든다.
"""

from __future__ import annotations

import math
from typing import Any

import bpy
from mathutils import Euler, Matrix, Vector

COLLECTIONS = ("Walls", "Openings", "Rooms", "Furniture", "Builtins", "Lights", "Cameras")


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear(h: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    """'#RRGGBB' → 선형 RGBA."""
    h = h.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return (_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b), alpha)


def reset_scene() -> bpy.types.Scene:
    """빈 장면에서 시작한다 (FR-3: 같은 계획 → 같은 결과)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene.unit_settings.length_unit = "METERS"
    return scene


def _collections(scene: bpy.types.Scene) -> dict[str, bpy.types.Collection]:
    out = {}
    for name in COLLECTIONS:
        col = bpy.data.collections.new(name)
        scene.collection.children.link(col)
        out[name] = col
    return out


def _materials(specs: dict[str, dict[str, Any]]) -> dict[str, bpy.types.Material]:
    out = {}
    for key in sorted(specs):
        sp = specs[key]
        mat = bpy.data.materials.new(key)
        alpha = 0.25 if sp.get("transparent") else 1.0
        rgba = hex_to_linear(sp["color_hex"], alpha)
        mat.diffuse_color = rgba
        mat.roughness = sp.get("roughness", 0.5)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = rgba
            bsdf.inputs["Roughness"].default_value = sp.get("roughness", 0.5)
            if sp.get("transparent"):
                bsdf.inputs["Alpha"].default_value = alpha
        mat["finish_code"] = key
        mat["kind"] = sp.get("kind", "")
        out[key] = mat
    return out


def _mesh_object(item: dict[str, Any], mats: dict[str, bpy.types.Material]) -> bpy.types.Object:
    me = bpy.data.meshes.new(item["name"])
    me.from_pydata([tuple(v) for v in item["verts"]], [], [tuple(f) for f in item["faces"]])
    for key in item["materials"]:
        me.materials.append(mats[key])
    if item["face_materials"]:
        me.polygons.foreach_set("material_index", item["face_materials"])
    me.validate(clean_customdata=False)
    me.update()
    obj = bpy.data.objects.new(item["name"], me)
    props = item.get("props", {})
    if "location" in props:
        obj.location = Vector(props["location"])
        obj.rotation_euler = Euler((0.0, 0.0, math.radians(props.get("rotation_z", 0.0))))
    if item.get("label"):
        obj["label"] = item["label"]
    for k, v in props.items():
        if isinstance(v, (str, int, float)) and k not in ("rotation_z",):
            obj[k] = v
    return obj


def _apply_cutters(
    cutters: list[dict[str, Any]], objects: dict[str, bpy.types.Object], scene: bpy.types.Scene
) -> None:
    """개구부 상자를 벽에서 빼고 적용한다 (FR-6)."""
    tmp = bpy.data.collections.new("_cutters")
    scene.collection.children.link(tmp)
    by_target: dict[str, list[bpy.types.Object]] = {}
    cutter_objs = []
    for c in cutters:
        me = bpy.data.meshes.new(c["name"])
        sx, sy, sz = (s / 2 for s in c["size"])
        verts = [(x * sx, y * sy, z * sz) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        me.from_pydata(verts, [], faces)
        ob = bpy.data.objects.new(c["name"], me)
        ob.location = Vector(c["center"])
        ob.rotation_euler = Euler((0.0, 0.0, math.radians(c["rotation_z"])))
        tmp.objects.link(ob)
        cutter_objs.append(ob)
        for t in c["targets"]:
            if t in objects:
                by_target.setdefault(t, []).append(ob)
    for name in sorted(by_target):
        wall = objects[name]
        for i, ob in enumerate(by_target[name]):
            mod = wall.modifiers.new(f"cut{i}", "BOOLEAN")
            mod.operation = "DIFFERENCE"
            mod.solver = "EXACT"
            mod.object = ob
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    for name in sorted(by_target):
        wall = objects[name]
        ev = wall.evaluated_get(dg)
        new = bpy.data.meshes.new_from_object(ev)
        old = wall.data
        wall.modifiers.clear()
        wall.data = new
        bpy.data.meshes.remove(old)
        new.name = name
    for ob in cutter_objs:
        me = ob.data
        bpy.data.objects.remove(ob)
        bpy.data.meshes.remove(me)
    bpy.data.collections.remove(tmp)


def kelvin_to_rgb(k: float) -> tuple[float, float, float]:
    """색온도 → RGB (0~1, 근사식)."""
    t = k / 100.0
    r = 255.0 if t <= 66 else 329.698727446 * ((t - 60) ** -0.1332047592)
    g = (
        99.4708025861 * math.log(t) - 161.1195681661
        if t <= 66
        else 288.1221695283 * ((t - 60) ** -0.0755148492)
    )
    b = 255.0 if t >= 66 else (0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307)
    return tuple(min(max(v, 0.0), 255.0) / 255.0 for v in (r, g, b))  # type: ignore[return-value]


def _light(lt: dict[str, Any]) -> bpy.types.Object:
    kind = lt["kind"]
    if kind == "point":
        data = bpy.data.lights.new(lt["name"], "POINT")
        data.shadow_soft_size = 0.05
    else:
        data = bpy.data.lights.new(lt["name"], "AREA")
        data.shape = {"area_disk": "DISK", "area_square": "SQUARE", "area_rect": "RECTANGLE"}[kind]
        data.size = max(lt["size"][0], 0.01)
        if kind == "area_rect":
            data.size_y = max(lt["size"][1], 0.01)
    data.energy = lt["energy_w"]
    data.color = kelvin_to_rgb(lt["color_temp_k"])
    ob = bpy.data.objects.new(lt["name"], data)
    ob.location = Vector(lt["location"])
    ob.rotation_euler = Euler(tuple(math.radians(a) for a in lt.get("rotation", (0, 0, 0))))
    return ob


def _camera(c: dict[str, Any]) -> bpy.types.Object:
    data = bpy.data.cameras.new(c["name"])
    data.lens = c["lens_mm"]
    data.sensor_fit = "HORIZONTAL"
    data.sensor_width = c["sensor_mm"]
    data.shift_x = c["shift_x"]
    data.shift_y = c["shift_y"]
    data.clip_start = 0.05
    data.clip_end = 200.0
    ob = bpy.data.objects.new(c["name"], data)
    ob.location = Vector(c["location"])
    ob.rotation_euler = Euler(tuple(math.radians(a) for a in c["rotation"]))
    if c.get("label"):
        ob["label"] = c["label"]
    return ob


def build(plan: dict[str, Any]) -> dict[str, Any]:
    """계획대로 장면을 만든다. 만든 객체 목록을 돌려준다."""
    scene = reset_scene()
    cols = _collections(scene)
    mats = _materials(plan["materials"])
    objects: dict[str, bpy.types.Object] = {}
    for item in plan["meshes"]:
        ob = _mesh_object(item, mats)
        cols[item["collection"]].objects.link(ob)
        objects[item["name"]] = ob
    _apply_cutters(plan["cutters"], objects, scene)
    for lt in plan["lights"]:
        ob = _light(lt)
        cols["Lights"].objects.link(ob)
    for c in plan["cameras"]:
        ob = _camera(c)
        cols["Cameras"].objects.link(ob)
    if plan["cameras"]:
        scene.camera = bpy.data.objects[plan["cameras"][0]["name"]]
    r = plan.get("render", {})
    scene.render.resolution_x = int(r.get("width", 1920))
    scene.render.resolution_y = int(r.get("height", 1080))
    scene.render.resolution_percentage = 100
    scene["project_id"] = plan["project_id"]
    scene["revision"] = plan["revision"]
    bpy.context.view_layer.update()
    return summary()


def summary() -> dict[str, Any]:
    """객체 이름·컬렉션·위치 목록 (AT-19 비교용)."""
    out = []
    for ob in sorted(bpy.data.objects, key=lambda o: o.name):
        col = ob.users_collection[0].name if ob.users_collection else ""
        out.append(
            {
                "name": ob.name,
                "collection": col,
                "type": ob.type,
                "location": [round(v, 6) for v in ob.location],
                "rotation": [round(v, 6) for v in ob.rotation_euler],
                "verts": len(ob.data.vertices) if ob.type == "MESH" else 0,
            }
        )
    return {"objects": out}


def save_blend(path: str) -> None:
    """`.blend` 저장 (상대 경로, FR-23)."""
    bpy.ops.wm.save_as_mainfile(filepath=path, relative_remap=True, compress=True)


def open_blend(path: str) -> dict[str, Any]:
    """저장한 .blend를 연다."""
    bpy.ops.wm.open_mainfile(filepath=path)
    return summary()


def absolute_paths() -> list[str]:
    """`.blend`에 남은 절대 경로 (FR-23: 있으면 실패)."""
    return sorted(p for p in bpy.utils.blend_paths(absolute=False) if not p.startswith("//"))


def _bounds(names: list[str]) -> tuple[Vector, Vector]:
    lo = Vector((math.inf,) * 3)
    hi = Vector((-math.inf,) * 3)
    for n in names:
        ob = bpy.data.objects[n]
        for corner in ob.bound_box:
            w = ob.matrix_world @ Vector(corner)
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
    return lo, hi


def render_preview(
    path: str,
    camera: str | None = None,
    width: int = 960,
    overview: bool = False,
    engine: str = "BLENDER_WORKBENCH",
) -> str:
    """미리보기 PNG (FR-21). overview면 천장을 숨기고 위에서 비스듬히 내려다본다 (빈 공간 확인용)."""
    scene = bpy.context.scene
    hidden = []
    tmp_cam = None
    if overview:
        for ob in bpy.data.collections["Rooms"].objects:
            if ob.name.endswith("_ceiling"):
                ob.hide_render = True
                hidden.append(ob)
        walls = [o.name for o in bpy.data.collections["Walls"].objects]
        lo, hi = _bounds(walls)
        center = (lo + hi) / 2
        center.z = 0.0
        span = max(hi.x - lo.x, hi.y - lo.y)
        data = bpy.data.cameras.new("_overview")
        data.lens = 35
        data.sensor_width = 36
        tmp_cam = bpy.data.objects.new("_overview", data)
        scene.collection.objects.link(tmp_cam)
        eye = center + Vector((-0.35 * span, -0.85 * span, 1.15 * span))
        direction = center - eye
        tmp_cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        tmp_cam.location = eye
        data.clip_end = span * 10
        scene.camera = tmp_cam
    elif camera:
        scene.camera = bpy.data.objects[camera]
    try:
        scene.render.engine = engine
    except TypeError:
        scene.render.engine = "BLENDER_WORKBENCH"
    if scene.render.engine == "BLENDER_WORKBENCH":
        sh = scene.display.shading
        sh.light = "STUDIO"
        sh.color_type = "MATERIAL"
        sh.show_shadows = True
        sh.show_cavity = True
        sh.cavity_type = "WORLD"
        sh.show_object_outline = True
    aspect = scene.render.resolution_y / scene.render.resolution_x if scene.render.resolution_x else 9 / 16
    scene.render.resolution_x = width
    scene.render.resolution_y = int(round(width * aspect))
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    for ob in hidden:
        ob.hide_render = False
    if tmp_cam is not None:
        data = tmp_cam.data
        bpy.data.objects.remove(tmp_cam)
        bpy.data.cameras.remove(data)
    return path


def world_matrix(name: str) -> Matrix:
    """테스트용: 객체의 월드 행렬."""
    return bpy.data.objects[name].matrix_world.copy()
