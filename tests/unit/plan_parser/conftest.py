"""도면 해석기 테스트 준비물: 합성 도면과 골든 정보."""

from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

import pytest

from interior3d.common.settings import load_settings
from interior3d.plan_parser import LayerMap, ParseResult, parse_drawing

ROOT = Path(__file__).resolve().parents[3]
SYN = ROOT / "testdata" / "synthetic"
sys.path.insert(0, str(ROOT / "tools"))


@lru_cache(maxsize=32)
def parsed(case: str, plan_candidate: int | None = None) -> ParseResult:
    """케이스 해석 결과 (테스트 사이에서 재사용)."""
    return parse_drawing(
        [SYN / "dxf" / f"{case}.dxf"],
        load_settings(home=ROOT, env={}),
        LayerMap.load(ROOT / "config" / "layer-map.example.toml"),
        project_id="test",
        plan_candidate=plan_candidate,
    )


def expected(case: str) -> dict:
    return json.loads((SYN / "expected" / f"{case}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def settings():
    return load_settings(home=ROOT, env={})


@pytest.fixture(scope="session")
def layer_map() -> LayerMap:
    return LayerMap.load(ROOT / "config" / "layer-map.example.toml")
