"""마감재: 샘플 사진 → 이음새 없는 무늬 + 요철·거칠기 맵 (FR-13~16). 외부 API를 쓰지 않는다."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

ROUGHNESS = {"glossy": 0.1, "satin": 0.4, "matte": 0.8}


def make_seamless(img: Image.Image, px: int = 1024, blend_ratio: float = 0.12) -> Image.Image:
    """가운데 정사각형(짧은 변의 80%)을 잘라 끝과 끝이 이어지게 섞는다."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    side = int(min(img.size) * 0.8)
    left, top = (img.width - side) // 2, (img.height - side) // 2
    margin = max(2, int(px * blend_ratio))
    full = px + margin
    a = np.asarray(
        img.crop((left, top, left + side, top + side)).resize((full, full), Image.Resampling.LANCZOS),
        dtype=float,
    )
    # 앞쪽 margin 구간을 "끝에서 이어지는 부분"에서 시작해 원래 무늬로 서서히 바꾼다
    t = np.linspace(0.0, 1.0, margin)
    w = (t * t * (3 - 2 * t))[None, :, None]
    x = a[:, :px].copy()
    x[:, :margin] = a[:, px:] * (1 - w) + a[:, :margin] * w
    y = x[:px].copy()
    w = w.transpose(1, 0, 2)
    y[:margin] = x[px:] * (1 - w) + x[:margin] * w
    return Image.fromarray(np.clip(np.rint(y), 0, 255).astype(np.uint8))


def normal_map(basecolor: Image.Image, strength: float = 2.0) -> Image.Image:
    """밝기를 높이로 보고 만든 요철 맵 (OpenGL 방식: 초록 = 위쪽)."""
    h = np.asarray(basecolor.convert("L"), dtype=float) / 255.0
    dx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) / 2
    dy = (np.roll(h, -1, axis=0) - np.roll(h, 1, axis=0)) / 2
    n = np.stack([-dx * strength, dy * strength, np.ones_like(h)], axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    return Image.fromarray(np.rint((n * 0.5 + 0.5) * 255).astype(np.uint8))


def roughness_map(basecolor: Image.Image, base: float) -> Image.Image:
    """광택 값 + 밝기에 따른 약간의 변화 (어두운 곳이 조금 더 거칠게)."""
    h = np.asarray(basecolor.convert("L"), dtype=float) / 255.0
    r = np.clip(base + (h.mean() - h) * 0.1, 0.02, 1.0)
    return Image.fromarray(np.rint(r * 255).astype(np.uint8))


def write_maps(
    basecolor: Image.Image,
    gloss: str,
    folder: Path,
    *,
    normal_strength: float = 2.0,
    roughness: dict[str, float] | None = None,
) -> dict[str, Path]:
    """basecolor·normal·roughness·썸네일을 쓰고 {역할: 경로}를 돌려준다."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    images = {
        "basecolor": basecolor,
        "normal": normal_map(basecolor, normal_strength),
        "roughness": roughness_map(basecolor, (roughness or ROUGHNESS)[gloss]),
        "thumbnail": basecolor.resize((512, 512), Image.Resampling.LANCZOS),
    }
    out = {}
    for role, im in images.items():
        out[role] = folder / f"{role}.png"
        im.save(out[role])
    return out
