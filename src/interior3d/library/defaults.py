"""기본 에셋: 도면 해석 직후 바로 조립할 수 있게 하는 최소 마감재와 회색 상자 (FR-9)."""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from interior3d.common.settings import Settings
from interior3d.library.store import PLACEHOLDER_CODE, Library

DEFAULT_CODES = ("FL-DEFAULT", "PT-WHITE-01", "FM-WHITE-01", PLACEHOLDER_CODE)


def _planks(px: int = 512, seed: int = 7) -> Image.Image:
    """마루 무늬 (가로로 4장, 세로로 이어짐). 무늬 끝이 서로 이어진다."""
    rng = np.random.default_rng(seed)
    base = np.array([176, 138, 91], dtype=float)
    out = np.zeros((px, px, 3))
    y = np.arange(px) / px * 2 * np.pi
    w = px // 4
    for i in range(4):
        x = np.arange(w) / w
        grain = sum(
            rng.uniform(2, 5)
            * np.sin(2 * np.pi * f * x[None, :] + rng.uniform(0, 6) + np.sin(y)[:, None] * 0.6)
            for f in (3, 7, 13)
        )
        shade = rng.uniform(-12, 12)
        out[:, i * w : (i + 1) * w] = base + shade + grain[..., None]
        out[:, i * w : i * w + 1] *= 0.72  # 판 사이 줄눈
        joint = int(rng.uniform(0.1, 0.9) * px)
        out[joint : joint + 1, i * w : (i + 1) * w] *= 0.72
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def register_defaults(lib: Library) -> list[str]:
    """없는 기본 에셋만 등록·승인한다. 새로 등록한 코드 목록을 돌려준다."""
    from interior3d.asset_gen.finish_material import write_maps
    from interior3d.asset_gen.geometry import write_box

    todo = [c for c in DEFAULT_CODES if c not in lib]
    if not todo:
        return []
    with tempfile.TemporaryDirectory(prefix="i3d-lib-") as tmp:
        t = Path(tmp)
        floor = {"name_ko": "기본 마루", "category": "floor", "size": (480, 1200), "applies_to": ["floor"]}
        film = {
            "name_ko": "기본 화이트 필름",
            "category": "film",
            "size": (1000, 1000),
            "applies_to": ["cabinet", "countertop"],
        }
        images = {"FL-DEFAULT": _planks(), "FM-WHITE-01": Image.new("RGB", (64, 64), "#F0F0EE")}
        for code, spec in (("FL-DEFAULT", floor), ("FM-WHITE-01", film)):
            if code not in todo:
                continue
            files = write_maps(images[code], "satin", t / code)
            lib.add_draft(
                {
                    "code": code,
                    "kind": "finish",
                    "name_ko": spec["name_ko"],
                    "category": spec["category"],
                    "finish": {
                        "tile_width": spec["size"][0],
                        "tile_height": spec["size"][1],
                        "gloss": "satin",
                        "applies_to": spec["applies_to"],
                    },
                },
                files,
            )
        if "PT-WHITE-01" in todo:
            lib.add_draft(
                {
                    "code": "PT-WHITE-01",
                    "kind": "paint",
                    "name_ko": "기본 화이트 페인트",
                    "category": "wall",
                    "paint": {"color_hex": "#F5F4F0", "gloss": "matte"},
                }
            )
        if PLACEHOLDER_CODE in todo:
            box = write_box((500, 500, 500), t / "box.glb", color_hex="#B0B0B0", name="gray")
            lib.add_draft(
                {
                    "code": PLACEHOLDER_CODE,
                    "kind": "furniture",
                    "name_ko": "회색 상자",
                    "category": "deco",
                    "dimensions": {"width": 500, "depth": 500, "height": 500},
                },
                {"model": box, "model_lowpoly": box},
            )
    for code in todo:
        lib.approve(code, by="system")
    return todo


def open_library(settings: Settings) -> Library:
    """설정의 라이브러리를 열고, 처음이면 기본 에셋을 등록한다."""
    lib = Library.from_settings(settings)
    register_defaults(lib)
    return lib
