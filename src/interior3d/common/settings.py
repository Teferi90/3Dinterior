"""설정 읽기: `config/settings.toml`(없으면 `settings.example.toml`) + 환경변수(.env 포함).

API 키 값은 설정 객체에 `SecretStr`로만 들고 있고, 로그·repr에는 절대 남기지 않는다.
"""

from __future__ import annotations

import logging
import os
import tomllib
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import SecretStr

log = logging.getLogger(__name__)

#: 저장소 루트 (src/interior3d/common/settings.py 기준). `INTERIOR3D_HOME` 환경변수로 바꿀 수 있다.
REPO_ROOT = Path(__file__).resolve().parents[3]


def project_home(env: Mapping[str, str] | None = None) -> Path:
    """설정·데이터 경로의 기준 폴더."""
    env = os.environ if env is None else env
    home = env.get("INTERIOR3D_HOME")
    return Path(home).resolve() if home else REPO_ROOT


def _deep_merge(base: dict[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def read_dotenv(path: Path) -> dict[str, str]:
    """`.env` 파일의 `KEY=VALUE` 줄을 읽는다 (따옴표·주석·export 허용)."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


class Settings:
    """설정 값 묶음. `settings["render"]["width_px"]` 또는 `settings.get("render", "width_px")`."""

    def __init__(
        self,
        data: dict[str, Any],
        *,
        home: Path,
        source: Path,
        env: Mapping[str, str],
    ) -> None:
        self._data = data
        self.home = home
        self.source = source
        self._env = dict(env)

    def __getitem__(self, section: str) -> dict[str, Any]:
        return self._data[section]

    def __contains__(self, section: str) -> bool:
        return section in self._data

    def __repr__(self) -> str:  # 키 값이 섞이지 않게 섹션 이름만
        return f"Settings(source={self.source.name!r}, sections={sorted(self._data)})"

    def get(self, section: str, key: str, default: Any = None) -> Any:
        """섹션의 값 하나. 없으면 default."""
        return self._data.get(section, {}).get(key, default)

    def as_dict(self) -> dict[str, Any]:
        """설정 전체의 복사본 (API 키 값은 들어 있지 않음: 키는 환경변수 이름만 적혀 있다)."""
        return _deep_merge({}, self._data)

    def path(self, key: str) -> Path:
        """`[paths]`의 값을 기준 폴더에 대한 절대 경로로."""
        value = self.get("paths", key, "")
        p = Path(value)
        return p if p.is_absolute() else (self.home / p)

    @property
    def data_dir(self) -> Path:
        """실행 중 생기는 파일 폴더 (`[paths] data_dir`)."""
        return self.path("data_dir")

    def api_key(self, section: str) -> SecretStr | None:
        """`[section] api_key_env`가 가리키는 환경변수의 키. 없으면 None. 값은 로그에 남기지 않는다."""
        env_name = self.get(section, "api_key_env")
        if not env_name:
            return None
        value = self._env.get(env_name)
        if not value:
            log.info("API 키 환경변수 %s 가 비어 있습니다 ([%s]).", env_name, section)
            return None
        log.info("API 키 환경변수 %s 를 읽었습니다 ([%s], 값은 기록하지 않음).", env_name, section)
        return SecretStr(value)


def load_settings(
    path: Path | None = None,
    *,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    """설정을 읽는다.

    순서: 기본값 = `config/settings.example.toml`, 그 위에 `config/settings.toml`(있으면) 또는 `path`.
    환경변수는 `os.environ` 위에 `<home>/.env`를 덧씌우지 않고, 없는 이름만 채운다.
    """
    home = (home or project_home(env)).resolve()
    example = home / "config" / "settings.example.toml"
    if not example.is_file():
        example = REPO_ROOT / "config" / "settings.example.toml"
    data = tomllib.loads(example.read_text(encoding="utf-8"))
    source = example
    override = path if path is not None else home / "config" / "settings.toml"
    if override.is_file():
        data = _deep_merge(data, tomllib.loads(override.read_text(encoding="utf-8")))
        source = override
    elif path is not None:
        raise FileNotFoundError(f"설정 파일이 없습니다: {path}")
    merged_env = read_dotenv(home / ".env")
    merged_env.update(os.environ if env is None else env)
    log.debug("설정을 읽었습니다: %s", source)
    return Settings(data, home=home, source=source, env=merged_env)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """프로세스 전체에서 한 번 읽은 설정 (명령줄용). 테스트는 `load_settings`를 직접 쓴다."""
    return load_settings()
