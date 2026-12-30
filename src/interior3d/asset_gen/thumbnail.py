"""Blender 없이 만드는 512×512 가구 썸네일 (흰 배경, 비스듬히 위에서, FR-10)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

_AZIMUTH = 30.0  # 정면(-Y)에서 옆으로 돌아간 각도
_ELEVATION = 45.0


def _face_colors(mesh: trimesh.Trimesh) -> np.ndarray:
    """면마다 색 하나 (0~1 RGB). 무늬 이미지가 있으면 면 중심에서 읽는다."""
    n = len(mesh.faces)
    mat = getattr(mesh.visual, "material", None)
    factor = getattr(mat, "baseColorFactor", None)
    base = np.array([0.7, 0.7, 0.7]) if factor is None else np.asarray(factor, dtype=float)[:3]
    if base.max() > 1.0:
        base = base / 255.0
    image = getattr(mat, "baseColorTexture", None)
    uv = getattr(mesh.visual, "uv", None)
    if image is None or uv is None or len(uv) != len(mesh.vertices):
        return np.tile(base, (n, 1))
    img = np.asarray(image.convert("RGB"), dtype=float) / 255.0
    h, w = img.shape[:2]
    c = np.asarray(uv)[mesh.faces].mean(axis=1)
    x = (np.mod(c[:, 0], 1.0) * (w - 1)).astype(int)
    y = ((1.0 - np.mod(c[:, 1], 1.0)) * (h - 1)).astype(int)
    return img[y, x] * (base if factor is not None else 1.0)


def render(meshes: list[trimesh.Trimesh], size: int = 512) -> Image.Image:
    """Z 위 메시를 간단한 깊이 버퍼로 그린다."""
    px = size * 2
    az, el = np.radians(_AZIMUTH), np.radians(_ELEVATION)
    eye = np.array([np.sin(az) * np.cos(el), -np.cos(az) * np.cos(el), np.sin(el)])
    right = np.cross([0, 0, 1], eye)
    right /= np.linalg.norm(right)
    up = np.cross(eye, right)
    tris = np.concatenate([m.vertices[m.faces] for m in meshes])
    colors = np.concatenate([_face_colors(m) for m in meshes])
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normals, axis=1)
    keep = length > 1e-9
    tris, colors, normals = tris[keep], colors[keep], normals[keep] / length[keep][:, None]
    light = np.array([-0.35, -0.6, 0.72])
    light /= np.linalg.norm(light)
    # 안팎이 뒤집힌 면도 보이게 보는 쪽으로 돌린 법선으로 밝기를 정한다
    normals = normals * np.where((normals @ eye) < 0, -1.0, 1.0)[:, None]
    shade = 0.55 + 0.45 * np.clip(normals @ light, 0, 1)
    colors = np.clip(colors * shade[:, None], 0, 1)
    p = np.stack([tris @ right, tris @ up, tris @ eye], axis=-1)
    lo, hi = p[..., :2].min(axis=(0, 1)), p[..., :2].max(axis=(0, 1))
    scale = px * 0.86 / max(float((hi - lo).max()), 1e-6)
    xy = (p[..., :2] - (lo + hi) / 2) * scale
    sx, sy = xy[..., 0] + px / 2, px / 2 - xy[..., 1]
    depth = np.full((px, px), -np.inf)
    out = np.ones((px, px, 3))
    for i in range(len(p)):
        x, y, z = sx[i], sy[i], p[i, :, 2]
        x0, x1 = max(int(x.min()), 0), min(int(np.ceil(x.max())) + 1, px)
        y0, y1 = max(int(y.min()), 0), min(int(np.ceil(y.max())) + 1, px)
        area = (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0])
        if abs(area) < 1e-9 or x1 <= x0 or y1 <= y0:
            continue
        gx = np.arange(x0, x1) + 0.5
        gy = (np.arange(y0, y1) + 0.5)[:, None]
        w1 = ((gx - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (gy - y[0])) / area
        w2 = ((x[1] - x[0]) * (gy - y[0]) - (gx - x[0]) * (y[1] - y[0])) / area
        w0 = 1 - w1 - w2
        zz = w0 * z[0] + w1 * z[1] + w2 * z[2]
        view = depth[y0:y1, x0:x1]
        hit = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6) & (zz > view)
        view[hit] = zz[hit]
        out[y0:y1, x0:x1][hit] = colors[i]
    img = Image.fromarray((out * 255).astype(np.uint8))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def write_thumbnail(meshes: list[trimesh.Trimesh], path: Path) -> Path:
    """썸네일 PNG를 쓴다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    render(meshes).save(path)
    return path
