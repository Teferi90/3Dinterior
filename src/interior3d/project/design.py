"""장면 명세에서 버전 요약 계산: 사용 에셋(`assets_used`)과 디자인 설정(`design`) (FR-4)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

UNKNOWN_HASH = "0" * 64


def finishes_map(scene: dict[str, Any]) -> dict[str, str]:
    """`"R-001.floor": "FL-OAK-01"`, `"W-005@R-001": ...`, `"B-001.finish": ...` 형식의 마감 표."""
    out: dict[str, str] = {}
    for r in scene.get("rooms", []):
        for part in ("floor", "wall", "ceiling"):
            out[f"{r['id']}.{part}"] = r["finishes"][part]
    for w in scene.get("walls", []):
        for ov in w.get("finish_overrides") or []:
            out[f"{w['id']}@{ov['room_id']}"] = ov["finish"]
    for b in scene.get("builtins", []):
        out[f"{b['id']}.finish"] = b["finish"]
        if b.get("countertop_finish"):
            out[f"{b['id']}.countertop"] = b["countertop_finish"]
    return out


def used_codes(scene: dict[str, Any]) -> list[tuple[str, str | None, str]]:
    """(코드, 변형, 쓰는 곳) 목록. 가구·문·창 → 마감 순. `#RRGGBB` 페인트는 에셋이 아니므로 뺀다."""
    out: list[tuple[str, str | None, str]] = []
    for f in scene.get("furniture", []):
        if f.get("asset_code"):
            out.append((f["asset_code"], f.get("variant"), f["id"]))
    for o in scene.get("openings", []):
        if o.get("asset_code"):
            out.append((o["asset_code"], None, o["id"]))
    for where, code in finishes_map(scene).items():
        if not code.startswith("#"):
            out.append((code, None, where))
    return out


def assets_used(scene: dict[str, Any], hash_of: Callable[[str], str | None]) -> list[dict[str, Any]]:
    """장부 `revisions[].assets_used`. 같은 (코드, 변형)은 한 항목으로 묶는다."""
    grouped: dict[tuple[str, str | None], list[str]] = {}
    for code, variant, where in used_codes(scene):
        grouped.setdefault((code, variant), []).append(where)
    out = []
    for (code, variant), where in grouped.items():
        item: dict[str, Any] = {"code": code}
        if variant:
            item["variant"] = variant
        item["asset_hash"] = hash_of(code) or UNKNOWN_HASH
        item["used_by"] = where
        out.append(item)
    return out


def design_summary(scene: dict[str, Any]) -> dict[str, Any]:
    """장부 `revisions[].design`."""
    render = scene["render"]
    return {
        "finishes": finishes_map(scene),
        "lighting_preset": render["lighting_preset"],
        "render": {"width": render["width"], "height": render["height"], "samples": render["samples"]},
        "camera_ids": [c["id"] for c in scene.get("cameras", [])],
    }
