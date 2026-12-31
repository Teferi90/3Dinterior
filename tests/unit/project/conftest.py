"""프로젝트 관리자 테스트 준비물."""

from __future__ import annotations

from pathlib import Path

import pytest

from interior3d.project import DictCatalog, ProjectManager

from .helpers import FakeModules, make_catalog


@pytest.fixture
def catalog() -> DictCatalog:
    return make_catalog()


@pytest.fixture
def fake() -> FakeModules:
    return FakeModules()


@pytest.fixture
def drawing(tmp_path: Path) -> Path:
    p = tmp_path / "upload" / "2612_예시거실주방.dwg"
    p.parent.mkdir()
    p.write_bytes(b"AC1032 fake dwg")
    return p


@pytest.fixture
def pm(tmp_path: Path, fake: FakeModules, catalog: DictCatalog) -> ProjectManager:
    return ProjectManager(tmp_path / "data", modules=fake, library=catalog)
