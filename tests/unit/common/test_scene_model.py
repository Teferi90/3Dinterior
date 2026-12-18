"""AT-0.1, AT-0.2: 장면 명세 모델 읽기·쓰기와 의미 검사."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from interior3d.common.scene_model import (
    RULES,
    SceneValidationError,
    load_scene,
    save_scene,
    scene_from_dict,
    validate_semantics,
)

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = sorted((ROOT / "schemas" / "examples").glob("*.json"))


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_at01_roundtrip_same_json(path: Path, tmp_path: Path) -> None:
    """AT-0.1 load_scene → save_scene 하면 의미상 같은 JSON."""
    scene = load_scene(path)
    out = tmp_path / "out.json"
    save_scene(scene, out)
    assert _load(out) == _load(path)


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_at02_examples_have_no_issues(path: Path) -> None:
    assert validate_semantics(load_scene(path)) == []


def _base() -> dict:
    return _load(ROOT / "schemas" / "examples" / "02-living-kitchen.json")


def _rev2() -> dict:
    return _load(ROOT / "schemas" / "examples" / "03-living-kitchen-rev2.json")


def _break_duplicate(s: dict) -> dict:
    s["furniture"][1]["id"] = s["furniture"][0]["id"]
    return s


def _break_duplicate_light(s: dict) -> dict:
    s["lights"] = [{"id": "W-001", "kind": "downlight", "position": [0, 0, 2400]}]
    return s


def _break_wall_ref(s: dict) -> dict:
    s["openings"][0]["wall_id"] = "W-999"
    return s


def _break_room_ref(s: dict) -> dict:
    s["furniture"][0]["room_id"] = "R-999"
    return s


def _break_override_ref(s: dict) -> dict:
    w = next(w for w in s["walls"] if w.get("finish_overrides"))
    w["finish_overrides"][0]["room_id"] = "R-999"
    return s


def _break_elevation_ref(s: dict) -> dict:
    s["elevations"][0]["wall_ids"] = ["W-999"]
    return s


def _break_opening_height(s: dict) -> dict:
    s["openings"][0]["head_height"] = s["openings"][0]["sill_height"]
    return s


def _break_opening_above_wall(s: dict) -> dict:
    o = s["openings"][0]
    wall = next(w for w in s["walls"] if w["id"] == o["wall_id"])
    o["head_height"] = wall["height"] + 100
    return s


def _break_orientation(s: dict) -> dict:
    s["rooms"][0]["outline"] = list(reversed(s["rooms"][0]["outline"]))
    return s


def _break_self_intersection(s: dict) -> dict:
    s["walls"][0]["outline"] = [[0, 0], [1000, 1000], [2000, 0], [2000, 1000], [1000, -10]]
    return s


def _break_revision0(s: dict) -> dict:
    s["revision"]["parent"] = 0
    return s


def _break_revision_target(s: dict) -> dict:
    s["revision"]["changes"][0]["target"] = "F-999"
    return s


def _break_revision_parent(s: dict) -> dict:
    s["revision"]["parent"] = s["revision"]["number"]
    return s


CASES = [
    ("duplicate_id", _base, _break_duplicate),
    ("duplicate_id", _base, _break_duplicate_light),
    ("missing_ref", _base, _break_wall_ref),
    ("missing_ref", _base, _break_room_ref),
    ("missing_ref", _base, _break_override_ref),
    ("missing_ref", _base, _break_elevation_ref),
    ("opening_height", _base, _break_opening_height),
    ("opening_above_wall", _base, _break_opening_above_wall),
    ("polygon_orientation", _base, _break_orientation),
    ("polygon_self_intersection", _base, _break_self_intersection),
    ("revision", _base, _break_revision0),
    ("missing_ref", _rev2, _break_revision_target),
    ("revision", _rev2, _break_revision_parent),
]


@pytest.mark.parametrize(("rule", "base", "breaker"), CASES, ids=lambda x: getattr(x, "__name__", str(x)))
def test_at02_each_rule_detected(rule: str, base, breaker) -> None:
    """AT-0.2 규칙마다 일부러 틀린 장면 → 해당 규칙 위반이 나옴."""
    s = breaker(copy.deepcopy(base()))
    rules = {i.rule for i in validate_semantics(s)}
    assert rule in rules, rules


def test_at02_unknown_asset_with_library() -> None:
    s = _base()
    codes = {f["asset_code"] for f in s["furniture"] if f.get("asset_code")}
    assert validate_semantics(s, library=codes) == []
    issues = validate_semantics(s, library=codes - {sorted(codes)[0]})
    assert {i.rule for i in issues} == {"unknown_asset"}


def test_at02_all_rules_covered() -> None:
    covered = {c[0] for c in CASES} | {"unknown_asset"}
    assert covered == set(RULES)


def test_schema_violation_raises() -> None:
    s = _base()
    s["units"] = "cm"
    with pytest.raises(SceneValidationError):
        scene_from_dict(s)


def test_save_refuses_invalid(tmp_path: Path) -> None:
    s = _break_wall_ref(_base())
    with pytest.raises(SceneValidationError):
        save_scene(s, tmp_path / "x.json")
    assert not (tmp_path / "x.json").exists()


def test_reparsed_root_revision_is_valid() -> None:
    """scene-spec 1.3: 다시 해석한 장면은 번호를 이어 받고 parent null + changes 없음."""
    s = _base()
    s["revision"]["number"] = 5
    assert validate_semantics(s) == []
    s["revision"]["changes"] = _rev2()["revision"]["changes"]
    assert {i.rule for i in validate_semantics(s)} == {"revision"}
