"""계획(JSON) → Blender 장면 (docs/modules/04-scene-assembler.md FR-2, FR-6, FR-20).

Blender 안에서만 돈다. 계획 층(`scene_builder/plan.py`)이 mm→m 변환과 모든 계산을 끝낸 값을 그대로 만든다.
"""

from __future__ import annotations

import math
import os
import re
import shutil
from typing import Any

import bpy
from mathutils import Euler, Matrix, Vector

COLLECTIONS = ("Walls", "Openings", "Rooms", "Furniture", "Builtins", "Lights", "Cameras", "Shell")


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
                _window_glass(mat)
            if sp.get("textures"):
                _add_textures(mat, bsdf, sp["textures"])
        mat["finish_code"] = key
        mat["kind"] = sp.get("kind", "")
        out[key] = mat
    return out


def _window_glass(mat: bpy.types.Material) -> None:
    """얇은 창유리: 빛은 그대로 통과하고 비스듬히 볼 때만 반사한다 (굴절 계산이 없어 잡티가 적다)."""
    tree = mat.node_tree
    out = next(n for n in tree.nodes if n.type == "OUTPUT_MATERIAL")
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    clear.inputs["Color"].default_value = (0.96, 0.98, 0.98, 1.0)
    gloss = tree.nodes.new("ShaderNodeBsdfAnisotropic")
    gloss.inputs["Roughness"].default_value = 0.0
    fresnel = tree.nodes.new("ShaderNodeFresnel")
    fresnel.inputs["IOR"].default_value = 1.45
    # 유리 상자의 뒷면은 전반사로 계산되어 햇빛을 막으므로 앞면만 반사한다
    side = tree.nodes.new("ShaderNodeNewGeometry")
    front = tree.nodes.new("ShaderNodeMath")
    front.operation = "SUBTRACT"
    front.inputs[0].default_value = 1.0
    tree.links.new(side.outputs["Backfacing"], front.inputs[1])
    amount = tree.nodes.new("ShaderNodeMath")
    amount.operation = "MULTIPLY"
    tree.links.new(fresnel.outputs["Fac"], amount.inputs[0])
    tree.links.new(front.outputs["Value"], amount.inputs[1])
    mix = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(amount.outputs["Value"], mix.inputs[0])
    tree.links.new(clear.outputs[0], mix.inputs[1])
    tree.links.new(gloss.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], out.inputs["Surface"])


def _add_textures(mat: bpy.types.Material, bsdf: bpy.types.Node, files: dict[str, str]) -> None:
    """마감재 이미지를 Principled BSDF에 연결한다 (FR-16). 무늬 크기는 UV에 들어 있다 (`_tile_uv`)."""
    tree = mat.node_tree
    for i, (role, path) in enumerate(sorted(files.items())):
        node = tree.nodes.new("ShaderNodeTexImage")
        node.name = node.label = role
        node.location = (-700, 300 - 300 * i)
        node.image = bpy.data.images.load(path, check_existing=True)
        if role == "basecolor":
            tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
            tree.nodes.active = node  # Workbench 미리보기는 활성 이미지 노드를 그린다
            continue
        node.image.colorspace_settings.name = "Non-Color"
        if role == "roughness":
            tree.links.new(node.outputs["Color"], bsdf.inputs["Roughness"])
        elif role == "normal":
            nm = tree.nodes.new("ShaderNodeNormalMap")
            nm.location = (-350, 300 - 300 * i)
            tree.links.new(node.outputs["Color"], nm.inputs["Color"])
            tree.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])


def _tile_uv(me: bpy.types.Mesh, specs: dict[str, dict[str, Any]]) -> None:
    """무늬가 실제 크기로 깔리게 UV를 만든다: 바닥·천장은 도면 X·Y, 벽·문짝은 면 가로·높이 기준."""
    tiles = [specs.get(m.name, {}).get("tile_m") if m else None for m in me.materials]
    if not any(tiles):
        return
    uv = me.uv_layers.get("UVMap") or me.uv_layers.new(name="UVMap")
    for poly in me.polygons:
        tile = tiles[poly.material_index]
        if not tile:
            continue
        n = poly.normal
        flat = abs(n.z) > 0.7
        length = math.hypot(n.x, n.y) or 1.0
        for li in poly.loop_indices:
            p = me.vertices[me.loops[li].vertex_index].co
            u, v = (p.x, p.y) if flat else ((-n.y * p.x + n.x * p.y) / length, p.z)
            uv.data[li].uv = (u / tile[0], v / tile[1])


class _Assets:
    """라이브러리 GLB: 파일마다 한 번만 가져와 메시를 함께 쓴다 (FR-12)."""

    def __init__(self, scene: bpy.types.Scene) -> None:
        self.scene = scene
        self.meshes: dict[str, bpy.types.Mesh] = {}
        self.variants: dict[tuple[str, str, str], bpy.types.Material] = {}

    def _import(self, path: str, code: str) -> bpy.types.Mesh:
        old_objects, old_mats = set(bpy.data.objects), set(bpy.data.materials)
        bpy.ops.import_scene.gltf(filepath=path)
        new = [o for o in bpy.data.objects if o not in old_objects]
        parts = sorted((o for o in new if o.type == "MESH"), key=lambda o: o.name)
        if not parts:
            raise RuntimeError(f"{code}: GLB 안에 메시가 없습니다")
        bpy.context.view_layer.update()
        for o in parts:  # 부모·축 변환을 메시에 적용해 원점 = 바닥면 중심, 정면 = -Y로 만든다
            matrix = o.matrix_world.copy()
            o.parent = None
            if o.data.users > 1:
                o.data = o.data.copy()
            o.data.transform(matrix)
            o.matrix_world = Matrix.Identity(4)
        if len(parts) > 1:
            for o in bpy.context.view_layer.objects:
                o.select_set(o in parts)
            bpy.context.view_layer.objects.active = parts[0]
            bpy.ops.object.join()
        me = parts[0].data
        me.name = code
        me["asset_code"] = code
        for o in [o for o in bpy.data.objects if o not in old_objects]:
            bpy.data.objects.remove(o)
        for mat in [x for x in bpy.data.materials if x not in old_mats]:
            slot = re.sub(r"\.\d{3}$", "", mat.name)
            mat["slot"] = slot
            mat.name = f"{code}:{slot}"
            _preview_color(mat)
        return me

    def place(self, item: dict[str, Any]) -> bpy.types.Object:
        """가구 하나를 놓는다. 색상 변형이면 그 객체의 재질만 사본으로 바꾼다 (FR-13, FR-14)."""
        path = item["file"]
        if path not in self.meshes:
            self.meshes[path] = self._import(path, item["code"])
        ob = bpy.data.objects.new(item["name"], self.meshes[path])
        ob.location = Vector(item["location"])
        ob.rotation_euler = Euler((0.0, 0.0, math.radians(item["rotation_z"])))
        ob["asset_code"] = item["code"]
        if item.get("label"):
            ob["label"] = item["label"]
        if item.get("variant"):
            ob["variant"] = item["variant"]
        if item.get("color_hex") and item.get("material_slot"):
            for slot in ob.material_slots:
                src = slot.material
                if src is not None and src.get("slot") == item["material_slot"]:
                    slot.link = "OBJECT"
                    slot.material = self._variant(src, item)
        return ob

    def _variant(self, src: bpy.types.Material, item: dict[str, Any]) -> bpy.types.Material:
        key = (src.name, item["variant"] or "", item["color_hex"])
        if key not in self.variants:
            mat = src.copy()
            mat.name = f"{src.name}:{item['variant']}"
            rgba = hex_to_linear(item["color_hex"])
            mat.diffuse_color = rgba
            bsdf = _principled(mat)
            if bsdf is not None:
                base = bsdf.inputs["Base Color"]
                if base.is_linked:
                    _tint(mat, base, rgba)
                    # Workbench는 활성 이미지 노드를 그대로 그리므로, 빈 노드를 활성으로 두어 새 색이 보이게 한다
                    blank = mat.node_tree.nodes.new("ShaderNodeTexImage")
                    blank.name = "preview_color"
                    mat.node_tree.nodes.active = blank
                base.default_value = rgba
            self.variants[key] = mat
        return self.variants[key]


def _principled(mat: bpy.types.Material) -> bpy.types.Node | None:
    if mat.node_tree is None:
        return None
    return next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)


def _base_image(mat: bpy.types.Material) -> bpy.types.Node | None:
    """기본색에 연결된 이미지 노드 (사이에 다른 노드가 있어도 찾는다)."""
    bsdf = _principled(mat)
    todo = [bsdf.inputs["Base Color"]] if bsdf is not None else []
    while todo:
        for link in todo.pop().links:
            if link.from_node.type == "TEX_IMAGE" and link.from_node.image is not None:
                return link.from_node
            todo += list(link.from_node.inputs)
    return None


def _image_mean(image: bpy.types.Image) -> list[float]:
    """이미지 평균색 (선형 RGB)."""
    small = image.copy()
    small.scale(16, 16)
    px = list(small.pixels)
    bpy.data.images.remove(small)
    n = len(px) // 4
    mean = [sum(px[i::4]) / n for i in range(3)]
    return [_srgb_to_linear(v) for v in mean] if image.colorspace_settings.name == "sRGB" else mean


def _preview_color(mat: bpy.types.Material) -> None:
    """Workbench 미리보기에 쓸 색·이미지를 정한다."""
    node = _base_image(mat)
    if node is not None:
        mat.node_tree.nodes.active = node
        mat.diffuse_color = (*_image_mean(node.image), 1.0)
        return
    bsdf = _principled(mat)
    if bsdf is not None:
        mat.diffuse_color = bsdf.inputs["Base Color"].default_value
        mat.node_tree.nodes.active = bsdf


def _tint(mat: bpy.types.Material, base: bpy.types.NodeSocket, rgba: tuple[float, ...]) -> None:
    """무늬 이미지의 밝고 어두운 결은 살리고 색만 바꾼다: 새 색 × (밝기 ÷ 평균 밝기)."""
    tree = mat.node_tree
    source = base.links[0].from_socket
    image = _base_image(mat)
    mean = _image_mean(image.image) if image is not None else [0.5, 0.5, 0.5]
    lum = max(0.2126 * mean[0] + 0.7152 * mean[1] + 0.0722 * mean[2], 0.02)
    gray = tree.nodes.new("ShaderNodeRGBToBW")
    tree.links.new(source, gray.inputs["Color"])
    ratio = tree.nodes.new("ShaderNodeMath")
    ratio.operation = "DIVIDE"
    ratio.inputs[1].default_value = lum
    tree.links.new(gray.outputs["Val"], ratio.inputs[0])
    mul = tree.nodes.new("ShaderNodeVectorMath")
    mul.operation = "SCALE"
    mul.inputs[0].default_value = rgba[:3]
    tree.links.new(ratio.outputs["Value"], mul.inputs["Scale"])
    tree.links.new(mul.outputs["Vector"], base)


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


def _light(lt: dict[str, Any]) -> bpy.types.Object:
    kind = lt["kind"]
    if kind == "point":
        data = bpy.data.lights.new(lt["name"], "POINT")
        data.shadow_soft_size = 0.05
    elif kind == "sun":
        data = bpy.data.lights.new(lt["name"], "SUN")
        data.angle = math.radians(lt["size"][0])
    else:
        data = bpy.data.lights.new(lt["name"], "AREA")
        data.shape = {"area_disk": "DISK", "area_square": "SQUARE", "area_rect": "RECTANGLE"}[kind]
        data.size = max(lt["size"][0], 0.01)
        if kind == "area_rect":
            data.size_y = max(lt["size"][1], 0.01)
    data.energy = lt["energy_w"]
    data.use_temperature = True
    data.temperature = lt["color_temp_k"]
    ob = bpy.data.objects.new(lt["name"], data)
    ob.location = Vector(lt["location"])
    ob.rotation_euler = Euler(tuple(math.radians(a) for a in lt.get("rotation", (0, 0, 0))))
    if not lt.get("visible", True):
        ob.visible_camera = ob.visible_glossy = False
    return ob


def _world(scene: bpy.types.Scene, lk: dict[str, Any]) -> None:
    """하늘과 노출 (FR-18, FR-19). 해는 따로 둔 SUN 광원이 맡는다."""
    world = bpy.data.worlds.new("Sky")
    scene.world = world
    world.use_nodes = True
    tree = world.node_tree
    sky = tree.nodes.new("ShaderNodeTexSky")
    sky.sky_type = "MULTIPLE_SCATTERING"
    sky.sun_disc = False
    sky.sun_elevation = math.radians(lk["sun_elevation_deg"])
    sky.sun_rotation = math.radians(90.0 - lk["sun_azimuth_deg"])  # Blender: +Y에서 시계 방향
    # 지평선 아래는 검게 나오므로, 창밖 아래쪽도 지평선 근처 하늘색으로 채운다
    coord = tree.nodes.new("ShaderNodeTexCoord")
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    floor = tree.nodes.new("ShaderNodeMath")
    floor.operation = "MAXIMUM"
    floor.inputs[1].default_value = 0.03
    join = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(coord.outputs["Generated"], split.inputs["Vector"])
    tree.links.new(split.outputs["X"], join.inputs["X"])
    tree.links.new(split.outputs["Y"], join.inputs["Y"])
    tree.links.new(split.outputs["Z"], floor.inputs[0])
    tree.links.new(floor.outputs["Value"], join.inputs["Z"])
    tree.links.new(join.outputs["Vector"], sky.inputs["Vector"])
    background = next(n for n in tree.nodes if n.type == "BACKGROUND")
    tree.links.new(sky.outputs["Color"], background.inputs["Color"])
    background.inputs["Strength"].default_value = lk["sky_strength"]
    view = scene.view_settings
    view.view_transform = "AgX"
    view.look = lk["look"]
    view.exposure = lk["exposure"]
    view.use_white_balance = True
    view.white_balance_temperature = lk["white_balance_k"]
    view.white_balance_tint = 0.0


def _cycles(scene: bpy.types.Scene, q: dict[str, Any], render: dict[str, Any]) -> None:
    """최종 렌더(Cycles) 설정을 .blend에 저장한다 (FR-21). 장치는 렌더할 때 고른다."""
    scene.render.engine = "CYCLES"
    c = scene.cycles
    c.samples = int(render.get("samples", 256))
    c.use_denoising = bool(render.get("denoise", True))
    c.denoiser = "OPENIMAGEDENOISE"
    c.use_adaptive_sampling = True
    c.adaptive_threshold = q["adaptive_threshold"]
    c.max_bounces = q["max_bounces"]
    c.diffuse_bounces = q["diffuse_bounces"]
    c.glossy_bounces = q["glossy_bounces"]
    c.transmission_bounces = q["transmission_bounces"]
    c.transparent_max_bounces = q["transparent_max_bounces"]
    c.sample_clamp_indirect = q["clamp_indirect"]
    c.caustics_reflective = c.caustics_refractive = False
    c.seed = 0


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
    for item in plan["meshes"]:
        _tile_uv(objects[item["name"]].data, plan["materials"])
    assets = _Assets(scene)
    placed = [assets.place(a) for a in plan.get("assets", [])]
    for ob in placed:
        cols["Furniture"].objects.link(ob)
    for lt in plan["lights"]:
        ob = _light(lt)
        cols["Lights"].objects.link(ob)
    _world(scene, plan["lighting"])
    for c in plan["cameras"]:
        ob = _camera(c)
        cols["Cameras"].objects.link(ob)
    if plan["cameras"]:
        scene.camera = bpy.data.objects[plan["cameras"][0]["name"]]
    r = plan.get("render", {})
    scene.render.resolution_x = int(r.get("width", 1920))
    scene.render.resolution_y = int(r.get("height", 1080))
    scene.render.resolution_percentage = 100
    _cycles(scene, plan["cycles"], r)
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
    """`.blend` 저장. 라이브러리 이미지는 .blend 기준 상대 경로로 연결한다 (FR-23)."""
    bpy.ops.wm.save_as_mainfile(filepath=path, relative_remap=True, compress=True)
    outside = [
        i for i in bpy.data.images if i.filepath and not i.packed_file and not i.filepath.startswith("//")
    ]
    if not outside:
        return
    for img in outside:
        try:
            img.filepath = bpy.path.relpath(img.filepath, start=os.path.dirname(path))
        except ValueError:  # Windows에서 다른 드라이브에 있으면 상대 경로가 없어 .blend에 넣는다
            img.pack()
            img.filepath = "//" + os.path.basename(img.filepath)
    bpy.ops.wm.save_as_mainfile(filepath=path, compress=True)


def save_bundle(folder: str, library_root: str | None) -> list[str]:
    """렌더 묶음의 `scene.blend`를 저장한다 (FR-22). 함께 복사한 이미지의 상대 경로 목록을 돌려준다.

    라이브러리 이미지는 `library/<kind>/<CODE>/...`로 옮겨 담고 상대 경로로 연결한다.
    """
    saved, copied = {}, []
    for img in bpy.data.images:
        if not img.filepath or img.packed_file:
            continue
        src = os.path.realpath(bpy.path.abspath(img.filepath))
        root = os.path.realpath(library_root) if library_root else ""
        inside = bool(root) and src.startswith(root + os.sep)
        rel = os.path.relpath(src, root) if inside else os.path.join("extra", os.path.basename(src))
        rel = "library/" + rel.replace(os.sep, "/")
        dst = os.path.join(folder, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        copied.append(rel)
        saved[img.name] = img.filepath
        img.filepath = "//" + rel
    path = os.path.join(folder, "scene.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False, compress=True)
    for name, old in saved.items():
        bpy.data.images[name].filepath = old
    return sorted(set(copied))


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
        for ob in [*bpy.data.collections["Rooms"].objects, *bpy.data.collections["Shell"].objects]:
            if ob.name.endswith("_ceiling") or ob.name == "SHELL-TOP":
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
        eye = center + Vector((-0.2 * span, -0.5 * span, 1.45 * span))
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
    view = scene.view_settings
    saved_view = (view.view_transform, view.look, view.exposure, view.use_white_balance)
    if scene.render.engine == "BLENDER_WORKBENCH":
        # 기본 설정(AgX)으로 그리면 마감 색이 어둡고 탁하게 보인다. 저장된 렌더 설정은 아래에서 되돌린다
        view.view_transform, view.look, view.exposure, view.use_white_balance = "Standard", "None", 0.9, False
        sh = scene.display.shading
        sh.light = "STUDIO"
        sh.color_type = "TEXTURE"  # 이미지가 없는 재질은 재질 색으로 그려진다
        sh.show_shadows = True
        sh.shadow_intensity = 0.3
        sh.show_cavity = True
        sh.cavity_type = "WORLD"
        sh.show_object_outline = True
    aspect = scene.render.resolution_y / scene.render.resolution_x if scene.render.resolution_x else 9 / 16
    scene.render.resolution_x = width
    scene.render.resolution_y = int(round(width * aspect))
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    view.view_transform, view.look, view.exposure, view.use_white_balance = saved_view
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
