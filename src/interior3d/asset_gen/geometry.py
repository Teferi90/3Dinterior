"""GLB 정리: 좌표축, 치수 맞춤, 면 수 줄이기.

메모리 안에서는 Z 위·정면 -Y·원점 = 바닥면 중심·단위 mm로 다루고, 파일(GLB)은 glTF 표준대로 Y 위·m로 쓴다.
Blender로 가져오면 다시 Z 위·정면 -Y가 된다. 그래서 GLB를 다른 도구로 열어 볼 때도 바르게 서 있다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import fast_simplification
import numpy as np
import trimesh
from trimesh.visual.material import PBRMaterial

#: glTF(Y 위) → Z 위: (x, y, z) → (x, -z, y)
Y_UP_TO_Z_UP = np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=float)
#: glTF에서 정면이 향하는 축 → Z 위 좌표에서 정면을 -Y로 돌리는 각도(도, 반시계)
FRONT_ROTATION = {"+z": 0.0, "+x": -90.0, "-z": 180.0, "-x": 90.0}


@dataclass
class FitResult:
    """치수 맞춤 결과. distortion = 축별 배율의 최대/최소 (1이면 비율이 사진과 같음)."""

    meshes: list[trimesh.Trimesh]
    distortion: float
    distortion_if_turned: float  # 90도 돌렸을 때의 값 (정면 방향이 틀렸는지 짐작용)


def rotation_z(degrees: float) -> np.ndarray:
    """Z축 기준 반시계 회전 행렬."""
    return trimesh.transformations.rotation_matrix(np.radians(degrees), [0, 0, 1])


def load_zup(path: Path) -> list[trimesh.Trimesh]:
    """GLB → Z 위 메시 목록 (단위 mm). 장면 안의 배치는 모두 적용한다."""
    scene = trimesh.load(str(path), file_type="glb", force="scene", process=False)
    out = []
    to_mm = Y_UP_TO_Z_UP.copy()
    to_mm[:3] *= 1000.0
    for node in sorted(scene.graph.nodes_geometry):
        matrix, name = scene.graph[node]
        geom = scene.geometry[name]
        if not isinstance(geom, trimesh.Trimesh) or not len(geom.faces):
            continue
        mesh = geom.copy()
        mesh.apply_transform(to_mm @ matrix)
        out.append(mesh)
    if not out:
        raise ValueError("GLB 안에 메시가 없습니다")
    return out


def save_glb(meshes: list[trimesh.Trimesh], path: Path) -> Path:
    """Z 위 메시(mm) → 표준 GLB(Y 위, m)."""
    to_gltf = np.linalg.inv(Y_UP_TO_Z_UP)
    to_gltf[:3] *= 0.001
    scene = trimesh.Scene()
    for i, m in enumerate(meshes):
        c = m.copy()
        c.apply_transform(to_gltf)
        scene.add_geometry(c, node_name=f"part_{i:02d}", geom_name=f"part_{i:02d}")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(scene.export(file_type="glb"))
    return path


def bounds(meshes: list[trimesh.Trimesh]) -> np.ndarray:
    """전체 경계 상자 [[최소], [최대]] (mm)."""
    b = np.array([m.bounds for m in meshes])
    return np.array([b[:, 0].min(axis=0), b[:, 1].max(axis=0)])


def extents(meshes: list[trimesh.Trimesh]) -> np.ndarray:
    """전체 크기 (가로, 깊이, 높이)."""
    b = bounds(meshes)
    return b[1] - b[0]


def transform(meshes: list[trimesh.Trimesh], matrix: np.ndarray) -> list[trimesh.Trimesh]:
    """모든 메시에 행렬을 적용한 사본."""
    out = []
    for m in meshes:
        c = m.copy()
        c.apply_transform(matrix)
        out.append(c)
    return out


def distortion(size: np.ndarray, target: tuple[float, float, float]) -> float:
    """축별 배율의 최대/최소."""
    s = np.asarray(target, dtype=float) / np.maximum(np.asarray(size, dtype=float), 1e-6)
    return float(s.max() / s.min())


def fit_to_size(meshes: list[trimesh.Trimesh], size_mm: tuple[float, float, float]) -> FitResult:
    """축마다 배율을 따로 계산해 치수에 정확히 맞추고 원점을 바닥면 중심으로 옮긴다 (FR-7, FR-8)."""
    b = bounds(meshes)
    ext = b[1] - b[0]
    if (ext < 1e-6).any():
        raise ValueError("두께가 없는 모델입니다")
    move = np.eye(4)
    move[:3, 3] = [-(b[0][0] + b[1][0]) / 2, -(b[0][1] + b[1][1]) / 2, -b[0][2]]
    scale = np.diag([*(np.asarray(size_mm, dtype=float) / ext), 1.0])
    return FitResult(
        meshes=transform(meshes, scale @ move),
        distortion=distortion(ext, size_mm),
        distortion_if_turned=distortion(ext[[1, 0, 2]], size_mm),
    )


def face_count(meshes: list[trimesh.Trimesh]) -> int:
    """면 수 합계."""
    return sum(len(m.faces) for m in meshes)


def _simplify(mesh: trimesh.Trimesh, target: int) -> trimesh.Trimesh:
    """면 수를 줄이고, 무늬 좌표(UV)는 합쳐진 원래 꼭짓점 중 가장 가까운 것에서 가져온다."""
    pts = np.asarray(mesh.vertices, dtype=np.float32)
    faces = np.asarray(mesh.faces, dtype=np.int32)
    _, _, collapses = fast_simplification.simplify(pts, faces, target_count=target, return_collapses=True)
    new_pts, new_faces, mapping = fast_simplification.replay_simplification(pts, faces, collapses)
    if not len(new_faces):
        return mesh
    visual = None
    uv = getattr(mesh.visual, "uv", None)
    if uv is not None and len(uv) == len(pts):
        d = np.full(len(pts), np.inf)
        ok = (mapping >= 0) & (mapping < len(new_pts))
        d[ok] = np.linalg.norm(pts[ok] - new_pts[mapping[ok]], axis=1)
        order = np.lexsort((d, mapping))
        order = order[ok[order]]
        first = np.unique(mapping[order], return_index=True)
        new_uv = np.zeros((len(new_pts), 2))
        new_uv[first[0]] = np.asarray(uv)[order[first[1]]]
        visual = trimesh.visual.TextureVisuals(uv=new_uv, material=mesh.visual.material)
    elif hasattr(mesh.visual, "material"):
        visual = trimesh.visual.TextureVisuals(material=mesh.visual.material)
    return trimesh.Trimesh(new_pts, new_faces, visual=visual, process=False)


def limit_faces(meshes: list[trimesh.Trimesh], max_faces: int) -> list[trimesh.Trimesh]:
    """전체 면 수를 max_faces 이하로 줄인다 (FR-9). 이미 적으면 그대로."""
    out = meshes
    ratio = 1.0
    for _ in range(6):
        total = face_count(out)
        if total <= max_faces:
            return out
        ratio *= max_faces / total * 0.98
        out = [_simplify(m, max(4, int(len(m.faces) * ratio))) if len(m.faces) > 12 else m for m in meshes]
    if face_count(out) > max_faces:
        raise ValueError(f"면 수를 {max_faces:,}개 이하로 줄이지 못했습니다")
    return out


def main_material(meshes: list[trimesh.Trimesh]) -> str | None:
    """가장 넓은 면적을 덮는 재질 이름 (색상 변형을 적용할 재질)."""
    area: dict[str, float] = {}
    for m in meshes:
        name = getattr(getattr(m.visual, "material", None), "name", None)
        if name:
            area[name] = area.get(name, 0.0) + float(m.area)
    return max(sorted(area), key=lambda k: area[k]) if area else None


def name_materials(meshes: list[trimesh.Trimesh]) -> None:
    """재질이 없으면 단색 재질을 만들고, 이름 없는 재질에 `mat_00`… 이름을 붙인다 (색상 변형이 이름으로 찾음)."""
    n = 0
    for m in meshes:
        mat = getattr(m.visual, "material", None)
        if mat is None:
            color = [int(v) for v in m.visual.main_color] if m.visual.defined else [160, 160, 160, 255]
            mat = PBRMaterial(baseColorFactor=color, metallicFactor=0.0, roughnessFactor=0.7)
            m.visual = trimesh.visual.TextureVisuals(material=mat)
        if not getattr(mat, "name", None):
            mat.name = f"mat_{n:02d}"
            n += 1


def write_box(size_mm: tuple[float, float, float], path: Path, *, color_hex: str, name: str) -> Path:
    """바닥면 중심이 원점인 단색 상자 GLB."""
    box = trimesh.creation.box(extents=size_mm)
    box.apply_translation([0, 0, size_mm[2] / 2])
    rgb = [int(color_hex[i : i + 2], 16) for i in (1, 3, 5)]
    box.visual = trimesh.visual.TextureVisuals(
        material=PBRMaterial(name=name, baseColorFactor=[*rgb, 255], metallicFactor=0.0, roughnessFactor=0.7)
    )
    return save_glb([box], path)
