"""장면 명세에서 버전 요약 계산: 사용 에셋(`assets_used`)과 디자인 설정(`design`) (FR-4)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from interior3d.common.scene_codes import finishes_map, used_codes

__all__ = ["assets_used", "design_summary", "finishes_map", "used_codes"]

UNKNOWN_HASH = "0" * 64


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
