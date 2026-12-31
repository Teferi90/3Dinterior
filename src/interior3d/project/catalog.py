"""프로젝트 관리자가 에셋 라이브러리에 묻는 것. 실제로는 `LibraryCatalog`(③), 테스트는 `DictCatalog`."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from interior3d.library import AssetNotFound, Library


@runtime_checkable
class AssetCatalog(Protocol):
    """에셋 조회 창구."""

    def get(self, code: str) -> dict[str, Any] | None:
        """코드의 asset.json 내용. 없으면 None."""

    def fits(self, code: str, footprint_mm: tuple[float, float], margin_mm: float = 0) -> bool:
        """가구가 그 자리(가로, 깊이)에 들어가는가."""

    def asset_hash(self, code: str) -> str | None:
        """에셋 내용 해시 (sha256 16진수 64자). 없으면 None."""


def canonical_hash(data: Any) -> str:
    """JSON으로 바꿀 수 있는 값의 sha256 (키 순서 무관)."""
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class DictCatalog:
    """asset.json dict 목록으로 만든 간단한 카탈로그."""

    def __init__(self, assets: Iterable[dict[str, Any]] = ()) -> None:
        self._assets: dict[str, dict[str, Any]] = {}
        for a in assets:
            self.put(a)

    @classmethod
    def from_dir(cls, root: Path) -> DictCatalog:
        """폴더 아래의 모든 `*.json` 에셋을 읽는다."""
        return cls(json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(root).rglob("*.json")))

    def put(self, asset: dict[str, Any]) -> None:
        """에셋을 넣거나 바꾼다."""
        self._assets[asset["code"]] = asset

    def get(self, code: str) -> dict[str, Any] | None:
        """코드의 에셋. 없으면 None."""
        return self._assets.get(code)

    def fits(self, code: str, footprint_mm: tuple[float, float], margin_mm: float = 0) -> bool:
        """가로·깊이가 footprint + margin 이하면 True (③ FR-5와 같은 판정)."""
        a = self._assets.get(code)
        dims = (a or {}).get("dimensions")
        if not dims:
            return False
        return dims["width"] <= footprint_mm[0] + margin_mm and dims["depth"] <= footprint_mm[1] + margin_mm

    def asset_hash(self, code: str) -> str | None:
        """asset.json 내용의 해시."""
        a = self._assets.get(code)
        return canonical_hash(a) if a is not None else None


class LibraryCatalog:
    """③ 에셋 라이브러리를 프로젝트 관리자에 연결한다."""

    def __init__(self, library: Library) -> None:
        self.library = library

    def get(self, code: str) -> dict[str, Any] | None:
        """코드의 asset.json 내용. 없으면 None."""
        try:
            return self.library.get(code).data
        except AssetNotFound:
            return None

    def fits(self, code: str, footprint_mm: tuple[float, float], margin_mm: float = 0) -> bool:
        """가구가 그 자리에 들어가는가. 없는 코드면 False."""
        return code in self.library and self.library.fits(code, footprint_mm, margin_mm)

    def asset_hash(self, code: str) -> str | None:
        """asset.json과 렌더용 파일의 해시."""
        return self.library.asset_hash(code)
