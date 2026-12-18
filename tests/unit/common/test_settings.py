"""AT-0.4: 설정 읽기와 API 키 처리."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from interior3d.common.settings import REPO_ROOT, load_settings

SECRET = "sk-test-DO-NOT-LOG-1234567890"


def _home(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    shutil.copy(REPO_ROOT / "config" / "settings.example.toml", tmp_path / "config")
    return tmp_path


def test_at04_example_used_when_no_settings(tmp_path: Path) -> None:
    """AT-0.4 settings.toml이 없으면 example 값으로 동작."""
    s = load_settings(home=_home(tmp_path), env={})
    assert s.source.name == "settings.example.toml"
    assert s["render"]["width_px"] == 1920
    assert s.get("budget", "monthly_limit_usd") == 130
    assert s.data_dir == tmp_path / "data"


def test_at04_settings_override(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / "config" / "settings.toml").write_text("[render]\nwidth_px = 3840\n", encoding="utf-8")
    s = load_settings(home=home, env={})
    assert s["render"]["width_px"] == 3840
    assert s["render"]["height_px"] == 1080  # 나머지는 example 값


def test_at04_api_key_from_env_not_logged(tmp_path: Path, caplog) -> None:
    """AT-0.4 환경변수의 API 키를 읽되 키 값을 로그에 남기지 않음."""
    caplog.set_level(logging.DEBUG)
    s = load_settings(home=_home(tmp_path), env={"TRIPO_API_KEY": SECRET})
    key = s.api_key("tripo")
    assert key is not None and key.get_secret_value() == SECRET
    assert SECRET not in caplog.text
    assert SECRET not in repr(s) and SECRET not in str(key) and SECRET not in repr(key)
    assert SECRET not in str(s.as_dict())


def test_at04_dotenv(tmp_path: Path, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    home = _home(tmp_path)
    (home / ".env").write_text(f'export RUNPOD_API_KEY="{SECRET}"\n# 주석\n', encoding="utf-8")
    s = load_settings(home=home, env={})
    assert s.api_key("runpod").get_secret_value() == SECRET
    assert s.api_key("tripo") is None
    assert SECRET not in caplog.text
