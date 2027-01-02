"""⑤ PC 렌더 AT-4, 7, 9, 11~14 (docs/modules/05-cloud-render.md 6장). Blender 대신 `fake_blender.py`를 띄운다."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
from filelock import FileLock

from interior3d.cli import main as cli_main
from interior3d.project import StageError
from interior3d.project.modules import ConnectedModules
from interior3d.render_cloud import local
from interior3d.render_cloud.gpu import GpuMemory
from interior3d.render_cloud.local import LocalRenderer
from interior3d.scene_builder import bundle as bundles

from ..asset_helpers import EXAMPLES, make_settings

FAKE = Path(__file__).with_name("fake_blender.py")


class Env:
    """묶음 하나와 가짜 Blender."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.settings = make_settings(tmp / "home")
        self.project = tmp / "p1"
        self.out = self.project / "renders" / "rev-0000"
        self.bundle = bundles.prepare(self.project / "bundle" / "rev-0000")
        (self.bundle / "scene.blend").write_bytes(b"BLENDER-fake")
        tex = self.bundle / "library" / "finish" / "FL-X" / "basecolor.png"
        tex.parent.mkdir(parents=True)
        tex.write_bytes(b"png")
        scene = json.loads((EXAMPLES / "02-living-kitchen.json").read_text(encoding="utf-8"))
        scene["render"].update(width=320, height=240)
        bundles.finish(self.bundle, ["library/finish/FL-X/basecolor.png"], scene, self.settings)
        self.calls_file = tmp / "calls.jsonl"
        monkeypatch.setenv("FAKE_CALLS", str(self.calls_file))
        self.monkeypatch = monkeypatch

    def renderer(self, mode: str, **kw: object) -> LocalRenderer:
        self.monkeypatch.setenv("FAKE_MODE", mode)
        kw.setdefault("gpu_memory", lambda: GpuMemory(1000, 8192))
        kw.setdefault("gpu_driver", lambda: "560.94")
        return LocalRenderer(self.settings, command=[sys.executable, str(FAKE)], **kw)

    @property
    def calls(self) -> list[dict]:
        if not self.calls_file.is_file():
            return []
        return [json.loads(x) for x in self.calls_file.read_text(encoding="utf-8").splitlines()]

    def result(self) -> dict:
        return json.loads((self.out / "render_result.json").read_text(encoding="utf-8"))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(tmp_path, monkeypatch)


def _codes(res: local.LocalRender) -> set[str]:
    return res.notices.codes()


def _alive(pid: int) -> bool:
    if os.name != "posix":
        pytest.skip("프로세스 확인은 리눅스·맥에서만")
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_at11_normal_flow(env: Env) -> None:
    """AT-11 카메라별 PNG, 비용 0, 시간·GPU 이름·메모리 기록 (FR-13)."""
    events: list[str] = []
    res = env.renderer("ok", on_event=lambda e: events.append(e["event"])).render(env.bundle, env.out)
    assert res.status == "done" and res.error_ko is None
    r = env.result()
    assert sorted(r["cameras"]) == ["CAM-01", "CAM-02", "CAM-03"]
    assert all((env.out / c["file"]).is_file() and c["seconds"] == 1.5 for c in r["cameras"].values())
    assert (r["cost_usd"], r["billed_seconds"], r["target"]) == (0, 0, "local")
    assert r["gpu"] == "NVIDIA GeForce RTX 3060 Ti"
    assert r["gpu_memory_mb"] == {"before": 1000, "peak": 1000, "total": 8192}
    assert events.count("done") == 3 and len(env.calls) == 1


def test_selected_cameras(env: Env) -> None:
    """고른 시점만 렌더하고, 없는 시점이면 Blender를 띄우지 않음."""
    assert env.renderer("ok").render(env.bundle, env.out, ["CAM-02"]).status == "done"
    assert env.calls[0]["cameras"] == ["CAM-02"]
    res = env.renderer("ok").render(env.bundle, env.out, ["CAM-99"])
    assert res.status == "failed" and "CAM-99" in res.error_ko and len(env.calls) == 1


def test_furniture_view(env: Env) -> None:
    """가구 번호를 주면 그 가구를 보는 확인용 시점으로 렌더한다. 시점을 안 주면 들어가지 않는다."""
    res = env.renderer("ok").render(env.bundle, env.out, ["F-001", "CAM-01"])
    assert res.status == "done" and list(res.cameras) == ["CAM-01", "F-001"]
    assert (env.out / "F-001.png").is_file()
    res = env.renderer("no_camera").render(env.bundle, env.out, ["F-999"])
    assert res.status == "failed" and "F-999" in res.error_ko
    assert res.notices.to_list()[-1]["code"] == "RENDER-008"


def test_at04_timeout_keeps_finished(env: Env) -> None:
    """AT-4 31분 지나면 timeout, 끝난 카메라 이미지는 남고 Blender는 꺼짐."""

    def clock() -> float:  # 첫 장이 끝나고 둘째 장을 시작하면 31분이 지난 것으로
        return 31 * 60.0 if (env.out / "CAM-02.part.png").is_file() else 0.0

    res = env.renderer("hang_second", clock=clock).render(env.bundle, env.out)
    assert res.status == "timeout" and sorted(res.cameras) == ["CAM-01"]
    assert "30분" in res.error_ko and "1/3" in res.error_ko
    assert (env.out / "CAM-01.png").is_file() and not (env.out / "CAM-02.part.png").exists()
    assert not _alive(env.calls[0]["pid"])


def test_at07_wrong_png_size(env: Env) -> None:
    """AT-7 크기가 다른 PNG면 실패."""
    res = env.renderer("wrong_size").render(env.bundle, env.out, ["CAM-01"])
    assert res.status == "failed" and res.cameras == {} and "RENDER-012" in _codes(res)
    assert "160×240" in res.error_ko


def test_at09_no_api_key_in_outputs(env: Env) -> None:
    """AT-9 환경에 API 키가 있어도 로그·결과 파일에 남지 않음 (가짜 Blender는 환경변수를 모두 출력함)."""
    env.monkeypatch.setenv("TRIPO_API_KEY", "tsk_SECRET123")
    env.monkeypatch.setenv("RUNPOD_API_KEY", "rp_SECRET123")
    env.renderer("ok").render(env.bundle, env.out)
    log = (env.out / "render.log").read_text(encoding="utf-8")
    assert "FAKE_MODE" in log
    assert all("SECRET123" not in p.read_text(errors="ignore") for p in env.out.iterdir())


def test_at12_no_optix_gpu(env: Env) -> None:
    """AT-12 OptiX GPU가 없으면 CPU로 렌더하지 않고 실패 + 드라이버 안내."""
    res = env.renderer("no_gpu").render(env.bundle, env.out)
    assert res.status == "failed" and _codes(res) == {"RENDER-001"}
    assert "드라이버" in res.error_ko and len(env.calls) == 1
    assert not list(env.out.glob("CAM-*.png"))


def test_at13_out_of_memory_retry(env: Env) -> None:
    """AT-13 메모리 부족 1회 → 남은 카메라만 2K 제한으로 다시 시도해 성공, 기록이 남음."""
    res = env.renderer("oom_once").render(env.bundle, env.out)
    assert res.status == "done" and sorted(res.cameras) == ["CAM-01", "CAM-02", "CAM-03"]
    assert [(c["limit"], c["cameras"]) for c in env.calls] == [
        (None, ["CAM-01", "CAM-02", "CAM-03"]),
        (2048, ["CAM-02", "CAM-03"]),
    ]
    r = env.result()
    assert (r["retries"], r["texture_limit_px"], r["error_ko"]) == (1, 2048, None)
    assert [n["code"] for n in r["notices"]] == ["RENDER-010"]


def test_at13_out_of_memory_twice(env: Env) -> None:
    """AT-13 두 번째도 부족하면 실패, 재시도는 1회만."""
    res = env.renderer("oom_always").render(env.bundle, env.out)
    assert res.status == "failed" and len(env.calls) == 2
    assert "RENDER-005" in _codes(res) and "메모리" in res.error_ko


def test_at15_optix_kernel_error_uses_cuda(env: Env) -> None:
    """AT-15 OptiX 커널 오류 → 남은 카메라만 CUDA로 렌더하고 드라이버 안내를 남김."""
    res = env.renderer("optix_bad").render(env.bundle, env.out)
    assert res.status == "done" and sorted(res.cameras) == ["CAM-01", "CAM-02", "CAM-03"]
    assert [(c["device"], c["cameras"]) for c in env.calls] == [
        ("OPTIX", ["CAM-01", "CAM-02", "CAM-03"]),
        ("CUDA", ["CAM-02", "CAM-03"]),
    ]
    r = env.result()
    assert (r["device"], r["driver"], r["retries"], r["error_ko"]) == ("CUDA", "560.94", 1, None)
    (note,) = r["notices"]
    assert (
        note["code"] == "RENDER-013" and "드라이버" in note["message_ko"] and "560.94" in note["message_ko"]
    )
    log = (env.out / "render.log").read_text(encoding="utf-8")
    assert log.count("FAKE_MODE") == 2  # 첫 실패 기록도 남음


def test_at15_cuda_fails_too(env: Env) -> None:
    """AT-15 CUDA도 안 되면 CPU로 바꾸지 않고 실패, 재시도는 1회만."""
    res = env.renderer("gpu_bad").render(env.bundle, env.out)
    assert [c["device"] for c in env.calls] == ["OPTIX", "CUDA"]
    assert res.status == "failed" and "RENDER-014" in _codes(res) and "드라이버" in res.error_ko


def test_at15_cuda_then_out_of_memory(env: Env) -> None:
    """CUDA로 바꾼 뒤 메모리가 모자라면 이미지를 줄여 다시 (FR-15와 FR-16이 함께)."""
    res = env.renderer("optix_then_oom").render(env.bundle, env.out)
    assert [(c["device"], c["limit"]) for c in env.calls] == [("OPTIX", None), ("CUDA", None), ("CUDA", 2048)]
    assert res.status == "done" and res.retries == 2 and _codes(res) == {"RENDER-010", "RENDER-013"}


def test_device_cuda_from_start(env: Env) -> None:
    """--device CUDA면 OptiX를 거치지 않음."""
    res = env.renderer("optix_bad").render(env.bundle, env.out, device="CUDA")
    assert res.status == "done" and [c["device"] for c in env.calls] == ["CUDA"] and not _codes(res)


def test_at14_cancel_stops_blender(env: Env) -> None:
    """AT-14 취소하면 Blender가 꺼지고 끝난 이미지는 남음."""
    stop = env.out / "CAM-02.part.png"
    res = env.renderer("hang_second", cancel=stop.is_file).render(env.bundle, env.out)
    assert res.status == "cancelled" and sorted(res.cameras) == ["CAM-01"]
    assert not _alive(env.calls[0]["pid"])


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_at14_exception_stops_blender(env: Env, error: type[BaseException]) -> None:
    """AT-14 지켜보는 중 예외·Ctrl+C가 나도 Blender가 남지 않고, Ctrl+C는 결과에 취소로 기록됨."""

    def boom() -> bool:
        if (env.out / "CAM-02.part.png").is_file():
            raise error
        return False

    with pytest.raises(error):
        env.renderer("hang_second", cancel=boom).render(env.bundle, env.out)
    assert not _alive(env.calls[0]["pid"])
    result = env.result()
    assert result["status"] == ("cancelled" if error is KeyboardInterrupt else "failed")
    assert sorted(result["cameras"]) == (["CAM-01"] if error is KeyboardInterrupt else [])


def test_fr12_one_job_at_a_time(env: Env) -> None:
    """FR-12 다른 렌더가 도는 중이면 시작하지 않음."""
    env.settings.data_dir.mkdir(parents=True, exist_ok=True)
    with FileLock(str(env.settings.data_dir / "render.lock")):
        res = env.renderer("ok").render(env.bundle, env.out)
    assert res.status == "failed" and "RENDER-006" in _codes(res) and env.calls == []


def test_fr14_old_blender_and_low_memory(env: Env) -> None:
    """FR-14 옛 Blender는 실패 안내, 남은 메모리가 적으면 경고만."""
    assert "RENDER-002" in _codes(env.renderer("old").render(env.bundle, env.out))
    res = env.renderer("ok", gpu_memory=lambda: GpuMemory(7000, 8192)).render(env.bundle, env.out)
    assert res.status == "done" and _codes(res) == {"RENDER-011"}


def test_crash_and_broken_bundle(env: Env) -> None:
    """Blender가 죽거나 묶음 파일이 바뀌면 한국어 이유와 함께 실패."""
    res = env.renderer("crash").render(env.bundle, env.out)
    assert res.status == "failed" and "render.log" in res.error_ko and res.retries == 0
    (env.bundle / "library" / "finish" / "FL-X" / "basecolor.png").write_bytes(b"changed")
    res = env.renderer("ok").render(env.bundle, env.out)
    assert "RENDER-003" in _codes(res) and len(env.calls) == 1


def test_connected_render_stage(env: Env) -> None:
    """⑧ 연결: 시점 하나를 렌더하고, 실패 이유는 StageError로."""
    env.monkeypatch.setattr(
        local, "blender_command", lambda *_, **__: [sys.executable, str(FAKE)], raising=True
    )
    modules = ConnectedModules(env.settings)
    blend = env.project / "blend" / "rev-0000.blend"
    args = ({"id": "CAM-02"}, {"width": 320, "height": 240}, env.out / "CAM-02.png")
    env.monkeypatch.setenv("FAKE_MODE", "ok")
    res = modules.render(blend, *args)
    assert res.path.is_file() and res.cost_usd == 0 and res.job_id
    assert (env.out / "render_result_CAM-02.json").is_file()
    env.monkeypatch.setenv("FAKE_MODE", "no_gpu")
    with pytest.raises(StageError, match="드라이버"):
        modules.render(blend, *args)


def test_cli_estimate_and_runpod(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    """--estimate는 비용 0만 알리고, runpod는 아직 없다고 안내."""
    assert cli_main(["render", str(env.bundle), "--estimate"]) == 0
    assert "3장" in capsys.readouterr().out
    assert cli_main(["render", str(env.bundle), "--target", "runpod"]) == 1
    assert "RunPod" in capsys.readouterr().out and env.calls == []


def test_stop_process_force_kill() -> None:
    """부탁해도 안 끝나는 프로세스는 강제로 끝냄."""

    class Stubborn:
        log: list[str] = []

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            self.log.append("terminate")

        def kill(self) -> None:
            self.log.append("kill")

        def wait(self, timeout: float) -> int:
            if "kill" not in self.log:
                raise local.subprocess.TimeoutExpired("blender", timeout)
            return -9

    p = Stubborn()
    t0 = time.monotonic()
    local.stop_process(p)  # type: ignore[arg-type]
    assert p.log == ["terminate", "kill"] and time.monotonic() - t0 < 1
