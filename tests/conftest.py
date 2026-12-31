"""모든 테스트 공통: 사람의 PC 전용 설정(config/settings.toml, .env)을 읽지 않게 한다."""

from __future__ import annotations

import os

from interior3d.common.settings import SKIP_LOCAL_ENV


def pytest_configure(config) -> None:  # noqa: ARG001
    """단위 테스트가 저장소의 settings.toml·.env 대신 settings.example.toml 값만 쓰게 한다."""
    os.environ[SKIP_LOCAL_ENV] = "1"
