"""Blender 없이 만드는 512×512 가구 썸네일 (흰 배경, 비스듬히 위에서, FR-10)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

_AZIMUTH = 30.0  # 정면(-Y)에서 옆으로 돌아간 각도
_ELEVATION = 45.0


def _surface(mesh: trimesh.Trimesh) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
    """(바탕색 RGB 0~1, 무늬 이미지, 면마다 UV 3개). 무늬가 없으면 뒤의 둘은 None."""
    mat = getattr(mesh.visual, "material", None)
    factor = getattr(mat, "baseColorFactor", None)
    image = getattr(mat, "baseColorTexture", None)
    uv = getattr(mesh.visual, "uv", None)
    textured = image is not None and uv is not None and len(uv) == len(mesh.vertices)
    base = np.ones(3) if textured else np.full(3, 0.7)
    if factor is not None:
        base = np.asarray(factor, dtype=float)[:3]
        base = base / 255.0 if base.max() > 1.0 else base
    if not textured:
        return base, None, None
    return base, np.asarray(image.convert("RGB"), dtype=float) / 255.0, np.asarray(uv)[mesh.faces]


def render(
    meshes: list[trimesh.Trimesh],
    size: int = 512,
    azimuth: float = _AZIMUTH,
    elevation: float = _ELEVATION,
) -> Image.Image:
    """Z 위 메시를 간단한 깊이 버퍼로 그린다. azimuth 0 = 정면(-Y)에서 본 모습, 각도는 도."""
    px = size * 2
    az, el = np.radians(azimuth), np.radians(elevation)
    eye = np.array([np.sin(az) * np.cos(el), -np.cos(az) * np.cos(el), np.sin(el)])
    right = np.cross([0, 0, 1], eye)
    right /= np.linalg.norm(right)
    up = np.cross(eye, right)
    tris = np.concatenate([m.vertices[m.faces] for m in meshes])
    surfaces = [_surface(m) for m in meshes]
    owner = np.repeat(np.arange(len(meshes)), [len(m.faces) for m in meshes])
    uvs = np.concatenate(
        [
            np.zeros((len(m.faces), 3, 2)) if s[2] is None else s[2]
            for m, s in zip(meshes, surfaces, strict=True)
        ]
    )
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normals, axis=1)
    keep = length > 1e-9
    tris, owner, uvs, normals = tris[keep], owner[keep], uvs[keep], normals[keep] / length[keep][:, None]
    light = np.array([-0.35, -0.6, 0.72])
    light /= np.linalg.norm(light)
    # 안팎이 뒤집힌 면도 보이게 보는 쪽으로 돌린 법선으로 밝기를 정한다
    normals = normals * np.where((normals @ eye) < 0, -1.0, 1.0)[:, None]
    shade = 0.55 + 0.45 * np.clip(normals @ light, 0, 1)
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
        if not hit.any():
            continue
        view[hit] = zz[hit]
        base, image, _ = surfaces[owner[i]]
        color = base * shade[i]
        if image is not None:
            t = uvs[i]
            u = (w0[hit] * t[0, 0] + w1[hit] * t[1, 0] + w2[hit] * t[2, 0]) % 1.0
            v = (w0[hit] * t[0, 1] + w1[hit] * t[1, 1] + w2[hit] * t[2, 1]) % 1.0
            h, w = image.shape[:2]
            color = color * image[((1.0 - v) * (h - 1)).astype(int), (u * (w - 1)).astype(int)]
        out[y0:y1, x0:x1][hit] = color
    img = Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def write_thumbnail(meshes: list[trimesh.Trimesh], path: Path) -> Path:
    """썸네일 PNG를 쓴다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    render(meshes).save(path)
    return path
