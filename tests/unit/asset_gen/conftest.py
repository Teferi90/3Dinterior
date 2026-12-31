"""② 테스트용 가짜 Tripo·배경 제거와 접수 도우미. 실제 외부 호출은 없다."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import trimesh
from PIL import Image

from interior3d.asset_gen.generator import AssetGenerator
from interior3d.asset_gen.intake import IntakeStore
from interior3d.asset_gen.tripo_client import TripoClient
from interior3d.common.cost_guard import CostGuard
from interior3d.common.settings import REPO_ROOT
from interior3d.library import Library

from ..asset_helpers import make_settings

FIXTURES = REPO_ROOT / "testdata" / "fixtures"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def y_up_box(width: float, depth: float, height: float, *, dense: bool = False) -> bytes:
    """glTF 방식(Y 위, m) 모델. 원점은 일부러 엉뚱한 곳에 둔다."""
    if dense:
        m = trimesh.creation.icosphere(subdivisions=6)  # 81,920면
        m.apply_scale([width / 2000, height / 2000, depth / 2000])
    else:
        m = trimesh.creation.box(extents=(width / 1000, height / 1000, depth / 1000))
    m.apply_translation([0.7, -0.3, 1.1])
    return trimesh.Scene([m]).export(file_type="glb")


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s


class FakeTripoClient(TripoClient):
    """응답은 testdata/fixtures/tripo, 결과 GLB는 `glb`. `states`는 상태 확인마다 차례로(마지막 것 반복)."""

    def __init__(self, settings: Any, glb: bytes) -> None:
        self.fake_clock = FakeClock()
        super().__init__(settings, clock=self.fake_clock, sleep=self.fake_clock.sleep)
        self.glb = glb
        self.states = ["running", "success"]
        self.calls: list[tuple[str, Any]] = []
        self._polls = 0

    def upload(self, path: Path) -> str:
        self.calls.append(("upload", Path(path).name))
        return f"token-{Path(path).stem}"

    def create_task(self, mode: str, images: dict[str, str]) -> str:
        self.calls.append(("create", (mode, dict(images))))
        self._polls = 0
        return f"task-{self.created:04d}"

    def get_task(self, task_id: str) -> dict[str, Any]:
        state = self.states[min(self._polls, len(self.states) - 1)]
        self._polls += 1
        return {**fixture(f"tripo/{state}.json"), "task_id": task_id}

    def download(self, url: str, dest: Path) -> Path:
        self.calls.append(("download", url))
        Path(dest).write_bytes(self.glb)
        return dest

    @property
    def created(self) -> int:
        return sum(k == "create" for k, _ in self.calls)

    @property
    def modes(self) -> list[str]:
        return [v[0] for k, v in self.calls if k == "create"]


class FakeRemover:
    def remove(self, src: Path, dest: Path) -> Path:
        with Image.open(src) as im:
            im.convert("RGBA").save(dest)
        return dest


@dataclass
class World:
    """생성기 한 벌."""

    home: Path
    settings: Any
    lib: Library
    intake: IntakeStore
    guard: CostGuard
    tripo: FakeTripoClient
    gen: AssetGenerator
    counter: list[int] = field(default_factory=lambda: [0])

    def photo(self, name: str, size: tuple[int, int] = (1200, 900)) -> Path:
        p = self.home / "photos" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, (200, 180, 150)).save(p)
        return p

    def sofa(self, photos: tuple[str, ...] = ("정면.jpg",), **over: Any) -> str:
        data = {**SOFA, **over}
        return self.intake.create(data, [self.photo(n) for n in photos])


SOFA: dict[str, Any] = {
    "kind": "furniture",
    "category": "sofa",
    "name_ko": "3인 패브릭 소파",
    "size_mm": [1000, 500, 800],
    "maker": "메이커",
}


@pytest.fixture
def world(tmp_path: Path) -> World:
    s = make_settings(tmp_path)
    s["tripo"]["front_axis"] = "+z"  # 가짜 모델은 정면이 이미 glTF +Z
    lib, intake, guard = Library.from_settings(s), IntakeStore.from_settings(s), CostGuard.from_settings(s)
    tripo = FakeTripoClient(s, y_up_box(1000, 500, 800))
    gen = AssetGenerator(s, lib, intake, guard, tripo=tripo, remover=FakeRemover())
    return World(tmp_path, s, lib, intake, guard, tripo, gen)
