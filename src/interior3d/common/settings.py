"""설정 읽기: `config/settings.toml`(없으면 `settings.example.toml`) + 환경변수(.env 포함).

API 키 값은 설정 객체에 `SecretStr`로만 들고 있고, 로그·repr에는 절대 남기지 않는다.
"""

from __future__ import annotations

import logging
import os
import re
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
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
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


#: 이 환경변수가 "1"이면 저장소의 `config/settings.toml`·`.env`(이 PC 전용 값)를 읽지 않는다.
#: 단위 테스트가 사람의 PC 설정에 흔들리지 않게 `tests/conftest.py`가 켠다.
SKIP_LOCAL_ENV = "INTERIOR3D_SKIP_LOCAL_SETTINGS"


class SettingsError(ValueError):
    """설정 파일을 읽지 못함. `message_ko`는 사용자에게 그대로 보여 준다."""

    def __init__(self, message_ko: str) -> None:
        super().__init__(message_ko)
        self.message_ko = message_ko


def _hint_for_line(line: str) -> str:
    """잘못된 설정 줄에서 흔한 실수를 찾아 고칠 방법을 돌려준다."""
    value = line.split("=", 1)[1].split("#", 1)[0].strip() if "=" in line else ""
    if re.match(r'^(""|\'\')\s*\S', value):
        return '원래 있던 "" 를 지우고 그 자리에 경로를 넣어 주세요.'
    if value.startswith('"') and "\\" in value:
        return "Windows 경로는 큰따옴표(\") 대신 작은따옴표(')로 감싸 주세요."
    if value and value[0] not in "\"'[{-+0123456789tf":
        return "경로·글자 값은 작은따옴표(')로 감싸 주세요."
    return "값을 따옴표로 한 번만 감쌌는지, 줄 끝에 다른 글자가 붙지 않았는지 확인해 주세요."


def _read_toml(path: Path) -> dict[str, Any]:
    """TOML 파일을 읽는다. 문법이 틀리면 줄 번호와 고칠 방법이 담긴 SettingsError."""
    text = path.read_text(encoding="utf-8-sig")
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        m = re.search(r"line (\d+), column (\d+)", str(e))
        lineno = int(m.group(1)) if m else 0
        lines = text.splitlines()
        bad = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
        where = f" {lineno}번째 줄" if lineno else ""
        raise SettingsError(
            f"설정 파일 {path} 의{where}에 문법 오류가 있습니다.\n"
            f"  문제의 줄: {bad.strip()}\n"
            f"  고칠 방법: {_hint_for_line(bad)}\n"
            f"  올바른 예: blender_bin = 'C:\\Program Files\\Blender Foundation\\Blender 5.2\\blender.exe'"
        ) from e


def write_dotenv(path: Path, name: str, value: str) -> None:
    """`.env`에 `NAME=값` 한 줄을 넣거나 바꾼다. 다른 줄은 그대로 둔다."""
    if not value or any(c.isspace() or not c.isprintable() or c in "\"'#" for c in value):
        raise ValueError("값이 비었거나 띄어쓰기·따옴표·보이지 않는 글자가 들어 있습니다")
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    keep = [x for x in lines if x.split("=", 1)[0].removeprefix("export ").strip() != name]
    path.write_text("\n".join([*keep, f"{name}={value}"]) + "\n", encoding="utf-8")
    if os.name == "posix":
        path.chmod(0o600)


def load_settings(
    path: Path | None = None,
    *,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    """설정을 읽는다.

    순서: 기본값 = `config/settings.example.toml`, 그 위에 `config/settings.toml`(있으면) 또는 `path`.
    파일 문법이 틀리면 `SettingsError`(한국어 안내 포함).
    환경변수는 `os.environ` 위에 `<home>/.env`를 덧씌우지 않고, 없는 이름만 채운다.
    """
    home = (home or project_home(env)).resolve()
    example = home / "config" / "settings.example.toml"
    if not example.is_file():
        example = REPO_ROOT / "config" / "settings.example.toml"
    data = _read_toml(example)
    source = example
    skip_local = os.environ.get(SKIP_LOCAL_ENV) == "1" and home == REPO_ROOT.resolve()
    override = path if path is not None else home / "config" / "settings.toml"
    if path is None and skip_local:
        override = home / "config" / "__skipped__.toml"
    if override.is_file():
        data = _deep_merge(data, _read_toml(override))
        source = override
    elif path is not None:
        raise FileNotFoundError(f"설정 파일이 없습니다: {path}")
    merged_env = {} if skip_local else read_dotenv(home / ".env")
    merged_env.update(os.environ if env is None else env)
    log.debug("설정을 읽었습니다: %s", source)
    return Settings(data, home=home, source=source, env=merged_env)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """프로세스 전체에서 한 번 읽은 설정 (명령줄용). 테스트는 `load_settings`를 직접 쓴다."""
    return load_settings()
