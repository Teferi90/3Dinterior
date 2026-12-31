"""레이어 대응표 (`config/layer-map.toml`, 없으면 example) 읽기와 레이어 이름 비교 (FR-2)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from interior3d.common.settings import REPO_ROOT


def norm_layer(name: str) -> str:
    """대소문자 무시, 앞뒤 공백 제거, 가운데 연속 공백은 하나로."""
    return re.sub(r"\s+", " ", name.strip()).casefold()


@dataclass
class Role:
    """3D 용도 하나."""

    name: str
    layers: set[str]
    ignore_linetypes: set[str] = field(default_factory=set)
    ignore_linetypes_on: dict[str, set[str]] = field(default_factory=dict)
    paper_space_only: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class LayerMap:
    """레이어 이름 → 역할."""

    def __init__(self, data: dict[str, Any], source: Path | None = None) -> None:
        self.data = data
        self.source = source
        self.roles: dict[str, Role] = {}
        self._by_layer: dict[str, str] = {}
        for name, r in data.get("roles", {}).items():
            layers = {norm_layer(x) for x in [*r.get("confirmed", []), *r.get("assumed", [])]}
            role = Role(
                name=name,
                layers=layers,
                ignore_linetypes={lt.upper() for lt in r.get("ignore_linetypes", [])},
                ignore_linetypes_on={
                    norm_layer(k): {v.upper() for v in vs}
                    for k, vs in r.get("ignore_linetypes_on", {}).items()
                },
                paper_space_only=bool(r.get("paper_space_only", False)),
                extra={k: v for k, v in r.items() if k not in ("confirmed", "assumed", "desc")},
            )
            self.roles[name] = role
            for layer in layers:
                self._by_layer.setdefault(layer, name)
        self.ignored = {norm_layer(x) for x in data.get("ignore", {}).get("layers", [])}
        self.sheet_titles: dict[str, list[str]] = data.get("sheet_titles", {})
        self.text_patterns: dict[str, list[re.Pattern[str]]] = {
            k: [re.compile(p) for p in v] for k, v in data.get("text_patterns", {}).items()
        }
        self.builtin_symbols: dict[str, str] = data.get("builtin_symbols", {})

    @classmethod
    def load(cls, path: Path | None = None, home: Path | None = None) -> LayerMap:
        """대응표 파일을 읽는다. path가 없으면 `config/layer-map.toml`, 그것도 없으면 example."""
        home = home or REPO_ROOT
        candidates = (
            [path]
            if path
            else [home / "config" / "layer-map.toml", home / "config" / "layer-map.example.toml"]
        )
        candidates.append(REPO_ROOT / "config" / "layer-map.example.toml")
        for p in candidates:
            if p and Path(p).is_file():
                return cls(tomllib.loads(Path(p).read_text(encoding="utf-8")), Path(p))
        raise FileNotFoundError("레이어 대응표 파일을 찾을 수 없습니다 (config/layer-map.example.toml).")

    def role_of(self, layer: str) -> str | None:
        """레이어의 역할 이름. 대응표에 없거나 무시 레이어면 None."""
        key = norm_layer(layer)
        if key in self.ignored:
            return None
        return self._by_layer.get(key)

    def layers_of(self, role: str) -> set[str]:
        """역할에 속한 (정규화된) 레이어 이름."""
        return self.roles[role].layers if role in self.roles else set()

    def is_known(self, layer: str) -> bool:
        """대응표 또는 무시 목록에 있는 레이어인가."""
        key = norm_layer(layer)
        return key in self.ignored or key in self._by_layer

    def ignores_linetype(self, role: str, layer: str, linetype: str) -> bool:
        """그 역할·레이어에서 이 선 종류는 3D에 세우지 않는가 (예: 가벽 숨은선)."""
        r = self.roles.get(role)
        if r is None:
            return False
        lt = linetype.upper()
        if lt in r.ignore_linetypes:
            return True
        return lt in r.ignore_linetypes_on.get(norm_layer(layer), set())

    def sheet_kind(self, text: str) -> str | None:
        """문자가 시트 제목이면 시트 종류. 긴 제목부터 비교 (`실측 평면도`가 `평면도`보다 먼저)."""
        t = re.sub(r"\s+", "", text)
        pairs = [
            (re.sub(r"\s+", "", title), kind)
            for kind, titles in self.sheet_titles.items()
            for title in titles
        ]
        for title, kind in sorted(pairs, key=lambda x: -len(x[0])):
            if title and title in t:
                return kind
        return None
