"""schemas/examples/의 예시가 스키마와 기본 일관성 규칙을 지키는지 확인한다.

이 테스트는 모듈 사이의 '계약'이 깨지지 않았는지 지키는 안전장치다.
스키마를 바꾸면 예시도 함께 고쳐서 이 테스트를 통과시켜야 한다 (CLAUDE.md '계약 변경 절차').
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "schemas"
SCENE_EXAMPLES = sorted((SCHEMAS / "examples").glob("*.json"))
ASSET_EXAMPLES = sorted((SCHEMAS / "examples" / "assets").glob("*.json"))


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _validator(name: str) -> Draft202012Validator:
    schema = _load(SCHEMAS / name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _signed_area(poly: list[list[float]]) -> float:
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1], strict=False)) / 2


def test_examples_exist() -> None:
    assert len(SCENE_EXAMPLES) >= 3
    assert len(ASSET_EXAMPLES) >= 3


@pytest.mark.parametrize("path", SCENE_EXAMPLES, ids=lambda p: p.name)
def test_scene_example_matches_schema(path: Path) -> None:
    errors = sorted(_validator("scene.schema.json").iter_errors(_load(path)), key=str)
    assert not errors, "\n".join(f"{list(e.path)}: {e.message}" for e in errors)


@pytest.mark.parametrize("path", ASSET_EXAMPLES, ids=lambda p: p.name)
def test_asset_example_matches_schema(path: Path) -> None:
    errors = sorted(_validator("asset.schema.json").iter_errors(_load(path)), key=str)
    assert not errors, "\n".join(f"{list(e.path)}: {e.message}" for e in errors)


@pytest.mark.parametrize("path", SCENE_EXAMPLES, ids=lambda p: p.name)
def test_scene_example_is_consistent(path: Path) -> None:
    """스키마로는 못 잡는 규칙: id 중복, 참조 대상 존재, 다각형 방향, 리비전 규칙."""
    s = _load(path)
    groups = ["walls", "openings", "rooms", "furniture", "builtins", "elevations", "cameras"]
    ids = [obj["id"] for g in groups for obj in s[g]]
    assert len(ids) == len(set(ids)), "id 중복"

    wall_ids = {w["id"] for w in s["walls"]}
    room_ids = {r["id"] for r in s["rooms"]}
    for o in s["openings"]:
        assert o["wall_id"] in wall_ids, o["id"]
        assert o["head_height"] > o["sill_height"], o["id"]
    for g in ("furniture", "builtins", "cameras"):
        for obj in s[g]:
            if "room_id" in obj:
                assert obj["room_id"] in room_ids, obj["id"]
    for w in s["walls"]:
        for ov in w.get("finish_overrides", []):
            assert ov["room_id"] in room_ids, w["id"]
    for e in s["elevations"]:
        assert set(e.get("wall_ids", [])) <= wall_ids, e["id"]

    polys = [w["outline"] for w in s["walls"]] + [r["outline"] for r in s["rooms"]]
    polys += [b["outline"] for b in s["builtins"]]
    polys += [z["outline"] for r in s["rooms"] for z in r.get("ceiling_zones", [])]
    for poly in polys:
        assert _signed_area(poly) > 0, f"다각형은 반시계 방향이어야 함: {poly}"

    rev = s["revision"]
    if rev["number"] == 0 or rev.get("parent") is None:
        # 도면에서 만든 장면 (리비전 0 또는 다시 해석한 장면, 1.3)
        assert rev.get("parent") is None and rev["changes"] == []
    else:
        assert rev["parent"] is not None and rev["parent"] < rev["number"]
        assert rev["changes"], "리비전 1 이상은 changes가 있어야 함"
        all_ids = set(ids)
        for c in rev["changes"]:
            assert c["target"] in all_ids, c


PROJECT_EXAMPLES = sorted((SCHEMAS / "examples" / "projects").glob("*.json"))
STAGE_ORDER = [
    "upload",
    "parse",
    "review_warnings",
    "assets",
    "cameras",
    "assemble",
    "preview",
    "render",
    "review_result",
]


def test_project_examples_exist() -> None:
    assert PROJECT_EXAMPLES


@pytest.mark.parametrize("path", PROJECT_EXAMPLES, ids=lambda p: p.name)
def test_project_example_matches_schema(path: Path) -> None:
    errors = sorted(_validator("project.schema.json").iter_errors(_load(path)), key=str)
    assert not errors, "\n".join(f"{list(e.path)}: {e.message}" for e in errors)


@pytest.mark.parametrize("path", PROJECT_EXAMPLES, ids=lambda p: p.name)
def test_project_example_is_consistent(path: Path) -> None:
    """단계 순서, 버전·도면·결과물 참조가 서로 맞는지."""
    p = _load(path)
    assert [s["id"] for s in p["stages"]] == STAGE_ORDER
    revs = [r["number"] for r in p["revisions"]]
    assert revs == sorted(set(revs)), "버전 번호 중복 또는 순서 틀림"
    assert p["current_revision"] in revs
    source_ids = {s["source_id"] for s in p["sources"]}
    for r in p["revisions"]:
        assert r["source_id"] in source_ids
        if r["number"] > 0:
            assert r["parent"] in revs and r["parent"] < r["number"]
    for o in p["outputs"]:
        assert o["revision"] in revs
        if "compare_with" in o:
            assert o["compare_with"] in revs
    out_ids = [o["output_id"] for o in p["outputs"]]
    assert len(out_ids) == len(set(out_ids))
