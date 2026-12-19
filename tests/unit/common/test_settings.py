"""AT-0.4: 설정 읽기와 API 키 처리."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest

from interior3d.common import settings as settings_mod
from interior3d.common.settings import REPO_ROOT, SettingsError, load_settings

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


def test_broken_settings_reports_line_and_fix(tmp_path: Path) -> None:
    """settings.toml 문법 오류: 줄 번호, 문제의 줄, 고칠 방법을 한국어로 알려 줌."""
    home = _home(tmp_path)
    bad = home / "config" / "settings.toml"
    bad.write_text("[paths]\noda_converter = \"\" 'C:\\ODA\\ODAFileConverter.exe'\n", encoding="utf-8")
    with pytest.raises(SettingsError) as e:
        load_settings(home=home, env={})
    msg = e.value.message_ko
    assert "2번째 줄" in msg and "oda_converter" in msg and '"" 를 지우고' in msg

    bad.write_text('[paths]\nblender_bin = "C:\\Program Files\\Blender\\blender.exe"\n', encoding="utf-8")
    with pytest.raises(SettingsError, match="작은따옴표"):
        load_settings(home=home, env={})


def test_settings_with_bom_and_single_quoted_windows_path(tmp_path: Path) -> None:
    """메모장이 붙이는 BOM과 작은따옴표 Windows 경로를 읽음."""
    home = _home(tmp_path)
    text = "[paths]\nblender_bin = 'C:\\Program Files\\Blender Foundation\\Blender 5.2\\blender.exe'\n"
    (home / "config" / "settings.toml").write_text(text, encoding="utf-8-sig")
    s = load_settings(home=home, env={})
    assert s.get("paths", "blender_bin").endswith("Blender 5.2\\blender.exe")


def test_repo_local_settings_ignored_in_tests(tmp_path: Path, monkeypatch) -> None:
    """테스트 중에는 저장소의 settings.toml·.env(사람 PC 전용)를 읽지 않음."""
    home = _home(tmp_path)
    (home / "config" / "settings.toml").write_text("깨진 = = 줄\n", encoding="utf-8")
    (home / ".env").write_text(f"TRIPO_API_KEY={SECRET}\n", encoding="utf-8")
    monkeypatch.setattr(settings_mod, "REPO_ROOT", home.resolve())
    monkeypatch.setenv(settings_mod.SKIP_LOCAL_ENV, "1")
    s = load_settings(home=home, env={})
    assert s.source.name == "settings.example.toml" and s.api_key("tripo") is None
    monkeypatch.setenv(settings_mod.SKIP_LOCAL_ENV, "0")
    with pytest.raises(SettingsError):
        load_settings(home=home, env={})


def test_cli_prints_settings_error(tmp_path: Path, monkeypatch, capsys) -> None:
    from interior3d.cli import main
    from interior3d.common.settings import get_settings

    home = _home(tmp_path)
    (home / "config" / "settings.toml").write_text(
        "[paths]\nblender_bin = C:\\blender.exe\n", encoding="utf-8"
    )
    monkeypatch.setenv("INTERIOR3D_HOME", str(home))
    get_settings.cache_clear()
    try:
        code = main(["parse", str(REPO_ROOT / "testdata" / "synthetic" / "dxf" / "c01_box_room.dxf")])
    finally:
        get_settings.cache_clear()
    assert code == 2
    err = capsys.readouterr().err
    assert "2번째 줄" in err and "작은따옴표" in err
