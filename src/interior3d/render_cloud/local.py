"""이 PC의 GPU로 묶음을 렌더한다 (docs/modules/05-cloud-render.md [PC] 항목)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout

from interior3d.common.scene_model import write_json_atomic
from interior3d.common.settings import Settings, get_settings
from interior3d.common.warnings import Notices
from interior3d.render_cloud.gpu import GpuMemory, read_driver, read_memory
from interior3d.scene_builder import bundle as bundles
from interior3d.scene_builder.runner import BlenderError, blender_command

log = logging.getLogger(__name__)

HANDLER = Path(__file__).with_name("worker") / "handler.py"
MIN_BLENDER = (5, 2)
POLL_S = 0.5
MEMORY_EVERY_S = 2.0
_OOM = re.compile(
    r"out of (gpu |device |shared |host |and |system )*memory|ERROR_OUT_OF_MEMORY|OUT_OF_DEVICE_MEMORY", re.I
)
# 드라이버가 OptiX 렌더 코드를 준비하지 못한 경우 (RTX 3060 Ti 첫 실행에서 실제로 나온 문구)
_OPTIX = re.compile(r"Failed to load OptiX kernel|OPTIX_ERROR_\w+")
_FURNITURE = re.compile(r"^F-\d{3,}$")
_CUDA = re.compile(r"Failed to \w+ CUDA|CUDA_ERROR_\w+")


@dataclass
class LocalRender:
    """렌더 결과. `to_dict`가 `render_result.json` 내용이다."""

    job_id: str
    status: str = "failed"  # done | failed | timeout | cancelled
    cameras: dict[str, dict[str, Any]] = field(default_factory=dict)
    gpu: str | None = None
    device: str | None = None  # 실제로 쓴 방식: OPTIX | CUDA | CPU
    driver: str | None = None
    error_ko: str | None = None
    notices: Notices = field(default_factory=Notices)
    retries: int = 0
    texture_limit_px: int | None = None
    gpu_memory: dict[str, int] | None = None
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """`render_result.json` 형식. PC 렌더는 비용이 0이다."""
        return {
            "job_id": self.job_id,
            "target": "local",
            "status": self.status,
            "cameras": self.cameras,
            "gpu": self.gpu,
            "device": self.device,
            "driver": self.driver,
            "gpu_memory_mb": self.gpu_memory,
            "seconds": round(self.seconds, 1),
            "billed_seconds": 0,
            "cost_usd": 0.0,
            "uploaded_bytes": 0,
            "retries": self.retries,
            "texture_limit_px": self.texture_limit_px,
            "notices": self.notices.to_list(),
            "error_ko": self.error_ko,
        }

    def fail(self, code: str, message_ko: str, status: str = "failed", ref: str | None = None) -> None:
        """실패 이유를 남긴다 (먼저 생긴 이유를 지우지 않음)."""
        self.status = status
        self.error_ko = self.error_ko or message_ko
        self.notices.add(code, "error", message_ko, ref)


@dataclass
class _Attempt:
    """Blender 한 번 실행한 결과."""

    events: list[dict[str, Any]]
    log_text: str
    returncode: int | None
    stop: str | None  # timeout | cancelled | interrupted(Ctrl+C) | None

    def find(self, kind: str) -> dict[str, Any] | None:
        return next((e for e in self.events if e["event"] == kind), None)

    def failed_with(self, pattern: re.Pattern[str]) -> bool:
        """실패했고, 오류 문구나 기록에 `pattern`이 있는가."""
        failed = self.returncode != 0 or self.find("error") is not None
        detail = (self.find("error") or {}).get("detail", "")
        return failed and bool(pattern.search(detail + "\n" + self.log_text))

    @property
    def out_of_memory(self) -> bool:
        return self.failed_with(_OOM)


def stop_process(proc: subprocess.Popen) -> None:
    """Blender가 남지 않게 끝낸다: 먼저 부탁하고, 10초 안에 안 끝나면 강제로 (FR-12)."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(10)


def _read_events(path: Path) -> list[dict[str, Any]]:
    """다 쓴 줄만 읽는다 (쓰는 중인 마지막 줄은 건너뜀)."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").split("\n")[:-1]
    return [json.loads(x) for x in lines if x.strip()]


def _png_size(path: Path) -> tuple[int, int] | None:
    from PIL import Image

    try:
        with Image.open(path) as im:
            im.load()
            return im.size
    except OSError:
        return None


class LocalRenderer:
    """PC 렌더 실행기. 시계·명령·GPU 확인은 테스트에서 가짜로 바꿀 수 있다."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        command: list[str] | None = None,
        clock: Callable[[], float] = time.monotonic,
        gpu_memory: Callable[[], GpuMemory | None] = read_memory,
        gpu_driver: Callable[[], str | None] = read_driver,
        cancel: Callable[[], bool] = lambda: False,
        on_event: Callable[[dict[str, Any]], None] = lambda _: None,
    ) -> None:
        self.settings = settings or get_settings()
        self.command = command
        self.clock = clock
        self.gpu_memory = gpu_memory
        self.gpu_driver = gpu_driver
        self.cancel = cancel
        self.on_event = on_event
        self._peak: dict[str, int] = {}

    def render(
        self,
        bundle: Path,
        out_dir: Path,
        cameras: list[str] | None = None,
        *,
        result_name: str = "render_result.json",
        **overrides: Any,
    ) -> LocalRender:
        """묶음을 렌더해 `<out_dir>/<CAM>.png`와 결과 JSON을 쓴다. overrides는 작업 값(samples 등)을 바꾼다.

        실패도 예외가 아니라 `status`·`error_ko`로 돌려준다. Ctrl+C는 결과를 쓴 뒤 다시 올린다.
        """
        bundle, out_dir = Path(bundle), Path(out_dir)
        t0 = self.clock()
        bad = bundles.check(bundle)
        if bad:
            res = LocalRender(bundle.name)
            res.fail(
                "RENDER-003",
                f"렌더 묶음에 파일이 없거나 바뀌었습니다: {', '.join(bad[:5])}. 3D 장면을 다시 만들어 주세요.",
            )
            return self._save(res, out_dir, result_name)
        job = json.loads((bundle / bundles.JOB).read_text(encoding="utf-8"))
        views = [c for c in dict.fromkeys(cameras or []) if _FURNITURE.match(c)]  # 가구 확인용 시점
        unknown = sorted(set(cameras or []) - set(job["cameras"]) - set(views))
        job.update({k: v for k, v in overrides.items() if v is not None})
        job["cameras"] = [c for c in job["cameras"] if cameras is None or c in cameras] + views
        job["job_id"] = bundles.make_job_id(job["project_id"], job["revision"])
        res = LocalRender(job["job_id"])
        if unknown or not job["cameras"]:
            what = f"없는 시점입니다: {', '.join(unknown)}" if unknown else "렌더할 시점이 없습니다."
            res.fail("RENDER-008", what)
            return self._save(res, out_dir, result_name)
        lock = FileLock(str(self.settings.data_dir / "render.lock"))
        Path(lock.lock_file).parent.mkdir(parents=True, exist_ok=True)
        try:
            with lock.acquire(timeout=0):
                self._render(bundle, out_dir, job, res, t0)
        except Timeout:
            res.fail(
                "RENDER-006",
                "이 PC에서 다른 투시도를 렌더하고 있습니다. 끝난 뒤 다시 시도해 주세요.",
            )
        except KeyboardInterrupt:
            res.fail("RENDER-007", "렌더를 취소했습니다.", "cancelled")
            raise
        except Exception as e:
            res.fail("RENDER-009", f"예상하지 못한 오류로 렌더를 멈췄습니다: {type(e).__name__}")
            raise
        finally:
            res.seconds = self.clock() - t0
            self._save(res, out_dir, result_name)
        return res

    # ------------------------------------------------------------------ 내부

    def _save(self, res: LocalRender, out_dir: Path, name: str) -> LocalRender:
        write_json_atomic(out_dir / name, res.to_dict())
        return res

    def _render(self, bundle: Path, out_dir: Path, job: dict[str, Any], res: LocalRender, t0: float) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        on_gpu = job["device"] != "CPU" and job["engine"] == "CYCLES"
        before = self.gpu_memory() if on_gpu else None
        res.driver = self.gpu_driver() if on_gpu else None
        (out_dir / "render.log").unlink(missing_ok=True)
        self._check_memory(before, res)
        deadline = t0 + job["timeout_minutes"] * 60
        self._peak = {}
        limit: int | None = None
        attempt: _Attempt | None = None
        while True:
            res.device = job["device"] if job["engine"] == "CYCLES" else None
            todo = {**job, "cameras": [c for c in job["cameras"] if c not in res.cameras]}
            try:
                attempt = self._run_blender(bundle, out_dir, todo, limit, deadline)
            except BlenderError as e:
                res.fail("RENDER-009", e.message_ko)
                break
            self._collect(attempt, out_dir, job, res)
            short = attempt.out_of_memory
            if not attempt.stop and not short and job["device"] == "OPTIX" and attempt.failed_with(_OPTIX):
                # OptiX 준비 실패: 같은 GPU에서 CUDA로 1번만 다시. CPU로는 바꾸지 않는다 (FR-16)
                log.warning("OptiX 실패, CUDA로 다시 시도: %s", self._detail(attempt))
                job = {**job, "device": "CUDA"}
                res.retries += 1
                res.notices.add(
                    "RENDER-013",
                    "warn",
                    "그래픽 드라이버가 OptiX(RTX 전용 가속) 렌더 코드를 준비하지 못해, 같은 그래픽 카드에서 CUDA 방식으로 "
                    f"바꿔 렌더합니다. 그림은 그대로 쓸 수 있지만 더 느릴 수 있습니다. {self._driver_advice(res)}",
                )
                continue
            if attempt.stop or not short or limit is not None:
                self._judge(attempt, job, res)
                break
            # 메모리 부족: 이미지를 줄여 1번만 다시 (FR-15)
            limit = int(self.settings.get("render", "oom_texture_limit_px", 2048))
            res.retries += 1
            res.texture_limit_px = limit
            res.notices.add(
                "RENDER-010",
                "warn",
                f"GPU 메모리가 부족해 이미지 크기를 최대 {limit}px로 줄여 다시 렌더했습니다.",
            )
        if before is not None:
            peak = max([before.used_mb, *self._peak.values()])
            res.gpu_memory = {"before": before.used_mb, "peak": peak, "total": before.total_mb}
        if attempt is not None and attempt.stop == "interrupted":
            raise KeyboardInterrupt

    @staticmethod
    def _detail(a: _Attempt) -> str:
        return (a.find("error") or {}).get("detail", "")[-500:]

    @staticmethod
    def _driver_advice(res: LocalRender) -> str:
        now = f" (지금 버전 {res.driver})" if res.driver else ""
        return (
            f"NVIDIA 그래픽 드라이버{now}를 nvidia.com에서 최신 Studio 드라이버로 업데이트하고 "
            "PC를 다시 시작해 주세요."
        )

    def _check_memory(self, mem: GpuMemory | None, res: LocalRender) -> None:
        need = int(self.settings.get("render", "min_free_gpu_mb", 3000))
        if mem is not None and mem.free_mb < need:
            res.notices.add(
                "RENDER-011",
                "warn",
                f"남은 GPU 메모리가 {mem.free_mb}MB뿐입니다. 다른 3D·영상 프로그램을 닫으면 렌더가 더 안정적입니다.",
            )

    def _run_blender(
        self, bundle: Path, out_dir: Path, job: dict[str, Any], limit: int | None, deadline: float
    ) -> _Attempt:
        cmd = self.command or blender_command(self.settings, script=HANDLER)
        # Blender에는 API 키가 필요 없으므로 넘기지 않는다
        env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")}
        with tempfile.TemporaryDirectory(prefix="i3d-render-") as tmp:
            job_path, events_path = Path(tmp) / "job.json", Path(tmp) / "events.jsonl"
            job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
            args = [
                "--bundle",
                str(bundle.resolve()),
                "--job",
                str(job_path),
                "--out",
                str(out_dir.resolve()),
            ]
            args += ["--events", str(events_path)]
            if limit:
                args += ["--texture-limit", str(limit)]
            log_path = out_dir / "render.log"
            with open(log_path, "ab") as log_file:  # 다시 시도해도 앞 기록을 남긴다
                log_start = log_file.tell()
                proc = subprocess.Popen(
                    [*cmd, *args],
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    env=env,
                )
                try:
                    stop = self._watch(proc, events_path, deadline)
                except KeyboardInterrupt:  # 끝난 이미지를 결과에 담은 뒤 `render`가 다시 올린다
                    stop = "interrupted"
                finally:  # 정상·시간 초과·취소·예외·Ctrl+C 모두
                    stop_process(proc)
            events = _read_events(events_path)
            text = log_path.read_bytes()[log_start:].decode("utf-8", errors="replace")
        for cam in job["cameras"]:
            with contextlib.suppress(OSError):
                (out_dir / f"{cam}.part.png").unlink(missing_ok=True)
        return _Attempt(events, text, proc.returncode, stop)

    def _watch(self, proc: subprocess.Popen, events_path: Path, deadline: float) -> str | None:
        """끝날 때까지 지켜보며 진행 상황을 알리고 GPU 메모리를 잰다."""
        seen, next_memory = 0, 0.0
        camera: str | None = None
        on_gpu = False
        while True:
            running = proc.poll() is None
            events = _read_events(events_path)
            for e in events[seen:]:
                camera = e["camera"] if e["event"] == "start" else camera
                on_gpu = on_gpu or (e["event"] == "device" and e["names"] not in ([], ["CPU"]))
                self.on_event(e)
            seen = len(events)
            if not running:
                return None
            if self.cancel():
                return "cancelled"
            now = self.clock()
            if now >= deadline:
                return "timeout"
            if on_gpu and camera and now >= next_memory:
                mem = self.gpu_memory()
                if mem is not None:
                    self._peak[camera] = max(self._peak.get(camera, 0), mem.used_mb)
                next_memory = now + MEMORY_EVERY_S
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(POLL_S)

    def _collect(self, a: _Attempt, out_dir: Path, job: dict[str, Any], res: LocalRender) -> None:
        """끝난 카메라 이미지를 결과에 담는다. 크기가 다르면 실패 (FR-11)."""
        device = a.find("device")
        if device and device["names"]:
            res.gpu = ", ".join(device["names"])
        for e in a.events:
            if e["event"] != "done":
                continue
            cam, want = e["camera"], (job["width"], job["height"])
            size = _png_size(out_dir / f"{cam}.png")
            if size != want:
                got = f"{size[0]}×{size[1]}" if size else "열 수 없음"
                res.fail(
                    "RENDER-012", f"{cam} 이미지 크기가 다릅니다 ({got}, 기대 {want[0]}×{want[1]}).", ref=cam
                )
                continue
            res.cameras[cam] = {
                "seconds": e["seconds"],
                "file": f"{cam}.png",
                "cycles_memory_mb": e.get("cycles_memory_mb"),
                "gpu_memory_peak_mb": self._peak.get(cam),
            }

    def _judge(self, a: _Attempt, job: dict[str, Any], res: LocalRender) -> None:
        """마지막 실행 결과로 상태와 한국어 이유를 정한다."""
        if a.stop == "timeout":
            n = len(res.cameras)
            res.fail(
                "RENDER-004",
                f"{job['timeout_minutes']}분 안에 끝나지 않아 렌더를 멈췄습니다 (완료 {n}/{len(job['cameras'])}장).",
                "timeout",
            )
            return
        if a.stop in ("cancelled", "interrupted"):
            res.fail("RENDER-007", "렌더를 취소했습니다.", "cancelled")
            return
        blender, device, error = a.find("blender"), a.find("device"), a.find("error")
        if blender and tuple(blender["version"][:2]) < MIN_BLENDER:
            found = ".".join(map(str, blender["version"]))
            res.fail("RENDER-002", f"Blender {found}은(는) 쓸 수 없습니다. Blender 5.2 LTS를 설치해 주세요.")
        elif device is not None and not device["names"]:
            res.fail(
                "RENDER-001",
                f"렌더에 쓸 NVIDIA RTX 그래픽 카드({'CUDA' if job['device'] == 'CUDA' else 'OptiX'})를 찾지 못했습니다. NVIDIA 그래픽 드라이버를 최신으로 "
                "업데이트하고 PC를 다시 시작한 뒤 시도해 주세요.",
            )
        elif error is not None and error["kind"] == "no_camera":
            res.fail("RENDER-008", f"없는 시점이나 가구입니다: {error['detail']}", ref=error["detail"])
        elif a.out_of_memory:
            res.fail(
                "RENDER-005",
                "이미지 크기를 줄여도 GPU 메모리가 부족합니다. 다른 프로그램을 닫고 다시 시도해 주세요. "
                "계속되면 관리자에게 알려 주세요.",
            )
        elif job["device"] == "CUDA" and a.failed_with(_CUDA):
            res.fail(
                "RENDER-014",
                f"그래픽 드라이버 문제로 이 PC의 그래픽 카드에서 렌더하지 못했습니다. {self._driver_advice(res)} "
                "이미 최신이면 드라이버 설치 화면에서 '사용자 정의 설치 > 새로 설치'를 골라 다시 설치해 주세요.",
            )
        elif a.returncode != 0 or error is not None or len(res.cameras) < len(job["cameras"]):
            if res.error_ko is None:
                cam = (error or {}).get("camera")
                log.warning("렌더 실패: %s", self._detail(a))
                where = f"{cam} " if cam else ""
                res.fail(
                    "RENDER-009",
                    f"{where}렌더가 실패했습니다. 렌더 기록(render.log)을 확인해 주세요.",
                    ref=cam,
                )
        else:
            res.status = "done"
