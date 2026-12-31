"""명령줄 뼈대."""

from __future__ import annotations

import pytest

from interior3d.cli import main


def test_help_without_command(capsys) -> None:
    assert main([]) == 0
    assert "interior3d" in capsys.readouterr().out


def test_version(capsys) -> None:
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert "interior3d" in capsys.readouterr().out
