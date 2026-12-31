"""`interior3d project` 명령."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from interior3d.cli import main
from interior3d.common.settings import REPO_ROOT, get_settings


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    (tmp_path / "config").mkdir()
    shutil.copy(REPO_ROOT / "config" / "settings.example.toml", tmp_path / "config")
    monkeypatch.setenv("INTERIOR3D_HOME", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def test_project_create_status_run(home: Path, capsys) -> None:
    dwg = home / "a.dxf"
    dwg.write_text("0\nEOF\n")
    assert main(["project", "create", "예시", "--id", "demo-01", "--drawing", str(dwg)]) == 0
    assert (home / "data" / "projects" / "demo-01" / "project.json").is_file()
    assert main(["project", "status", "demo-01"]) == 0
    out = capsys.readouterr().out
    assert "다음 할 일" in out and "도면 읽기" in out
    # 도면 읽기(①)가 연결됨: 벽 없는 도면 → 실패 안내, 종료 코드 1
    assert main(["project", "run", "demo-01"]) == 1
    assert "벽이나 실을 찾지 못했습니다" in capsys.readouterr().out
    assert main(["project", "confirm", "demo-01", "cameras"]) == 2
