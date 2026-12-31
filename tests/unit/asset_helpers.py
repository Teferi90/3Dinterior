"""②③④ 테스트가 함께 쓰는 가짜 에셋 만들기 (작은 상자 GLB, 단색 이미지)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image

from interior3d.asset_gen.geometry import write_box
from interior3d.common.settings import REPO_ROOT, Settings, load_settings
from interior3d.library import Library

EXAMPLES = REPO_ROOT / "schemas" / "examples"


def make_settings(home: Path) -> Settings:
    """설정은 예시 파일 값, 데이터 폴더는 임시 폴더."""
    (home / "config").mkdir(parents=True, exist_ok=True)
    return load_settings(home=home, env={})


def make_library(home: Path) -> Library:
    return Library.from_settings(make_settings(home))


def example_asset(code: str) -> dict[str, Any]:
    return json.loads((EXAMPLES / "assets" / f"{code}.json").read_text(encoding="utf-8"))


def example_files(asset: dict[str, Any], work: Path) -> dict[str, Path]:
    """예시 asset.json이 가리키는 파일을 만들어 `add_draft`에 줄 dict로."""
    out: dict[str, Path] = {}
    files = asset.get("files", {})
    d = asset.get("dimensions")
    work = work / asset["code"]
    for role, rel in files.items():
        for r in rel if role == "sources" else [rel]:
            p = work / r
            p.parent.mkdir(parents=True, exist_ok=True)
            if r.endswith(".glb"):
                write_box((d["width"], d["depth"], d["height"]), p, color_hex="#D8CBB3", name="fabric")
            else:
                Image.new("RGB", (16, 16), (150, 120, 90)).save(p)
            out[r if role == "sources" else role] = p
    return out


def add_example(lib: Library, code: str, work: Path, approve: bool = True) -> None:
    a = example_asset(code)
    lib.add_draft(a, example_files(a, work))
    if approve:
        lib.approve(code, by="테스트")


def add_furniture(
    lib: Library,
    work: Path,
    code: str,
    size: tuple[float, float, float],
    *,
    category: str = "sofa",
    name: str = "시험 가구",
    approve: bool = True,
    **extra: Any,
) -> None:
    glb = write_box(size, work / f"{code}.glb", color_hex="#A0A0A0", name="body")
    lib.add_draft(
        {
            "code": code,
            "kind": "furniture",
            "name_ko": name,
            "category": category,
            "dimensions": dict(zip(("width", "depth", "height"), size, strict=True)),
            **extra,
        },
        {"model": glb, "model_lowpoly": glb},
    )
    if approve:
        lib.approve(code, by="테스트")
