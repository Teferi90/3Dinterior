"""Tripo API 클라이언트. Tripo 호출은 이 클래스 하나로만 한다 (FR-4).

요청 형식을 확인한 공식 문서 (글로벌 사이트, 2026-12-31 확인):
- https://developers.tripo3d.ai/en/docs/generation-image-to-model/standard
- https://developers.tripo3d.ai/en/docs/generation-multiview-to-model/standard
- https://developers.tripo3d.ai/en/docs/files.md , task-lifecycle.md , billing.md , error-handling.md
중국 사이트(tripo3d.com)는 계정·키·잔액이 따로라서 글로벌 키가 통하지 않는다.
실제 호출로는 아직 확인하지 않았다 (AT-14, 사람 허락 후).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from interior3d.common.settings import Settings

VIEW_ORDER = ("front", "left", "back", "right")


class TripoError(RuntimeError):
    """호출 실패. `task_id`가 있으면 작업은 만들어졌던 것."""

    def __init__(self, message_ko: str, *, task_id: str | None = None, maybe_charged: bool = False) -> None:
        super().__init__(message_ko)
        self.message_ko = message_ko
        self.task_id = task_id
        self.maybe_charged = maybe_charged


@dataclass(frozen=True)
class TripoResult:
    """성공한 작업."""

    task_id: str
    model_url: str
    credits: float | None


class TripoClient:
    """이미지 업로드 → 작업 생성 → 상태 확인 → 내려받기."""

    def __init__(
        self,
        settings: Settings,
        *,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._conf = settings["tripo"]
        self._settings = settings
        self._http = http
        self._clock = clock
        self._sleep = sleep

    # ------------------------------------------------------------ 통신

    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(timeout=httpx.Timeout(120.0, connect=20.0), follow_redirects=True)
        return self._http

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        key = self._settings.api_key("tripo")
        if key is None:
            raise TripoError("Tripo API 키가 없습니다. interior3d asset tripo-key 명령으로 넣어 주세요.")
        url = self._conf["base_url"].rstrip("/") + path
        try:
            r = self._client().request(
                method, url, headers={"Authorization": f"Bearer {key.get_secret_value()}"}, **kwargs
            )
        except httpx.HTTPError as e:
            raise TripoError(f"Tripo에 연결하지 못했습니다 ({type(e).__name__}).") from e
        try:
            body = r.json()
        except ValueError:
            body = {}
        code = body.get("code") if isinstance(body, dict) else None
        if r.status_code >= 400 or code != 0 or not isinstance(body.get("data"), dict):
            raise TripoError(self._reason(r.status_code, code))
        return body["data"]

    @staticmethod
    def _reason(status: int, code: Any) -> str:
        if status == 401:
            return (
                "Tripo API 키가 올바르지 않습니다. 글로벌 사이트(developers.tripo3d.ai)에서 만든 키인지 "
                "확인해 주세요."
            )
        if status == 403 and code == 2010:
            return "Tripo 잔액이 부족합니다. Tripo 화면에서 충전해 주세요."
        if status == 429:
            return "Tripo 요청이 너무 많습니다. 잠시 후 다시 시도해 주세요."
        return f"Tripo가 오류를 돌려줬습니다 (HTTP {status}, 코드 {code})."

    # ------------------------------------------------------------ 기능

    def upload(self, path: Path) -> str:
        """이미지를 올리고 file_token을 받는다."""
        path = Path(path)
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        data = self._call(
            "POST", "/files", files={"file": (f"photo{path.suffix.lower()}", path.read_bytes(), mime)}
        )
        return str(data["file_token"])

    def create_task(self, mode: str, images: dict[str, str]) -> str:
        """생성 작업을 만든다. images = {방향: file_token}. 과금되는 호출이라 자동으로 다시 보내지 않는다."""
        c = self._conf
        payload: dict[str, Any] = {
            "model": c["model"],
            "texture": c["texture"],
            "pbr": c["pbr"],
            "texture_quality": c["texture_quality"],
            "geometry_quality": c["geometry_quality"],
            # 받은 뒤 이 PC에서 면을 줄이지 않아도 되게 한도보다 조금 적게 요청한다
            "face_limit": int(self._settings.get("asset_gen", "max_faces", 300000) * 0.9),
        }
        if c.get("upscale") and str(c["model"]).startswith("v3.5"):
            payload["upscale"] = True
        if mode == "multiview_to_model":
            payload["inputs"] = [{v: images[v]} for v in VIEW_ORDER if v in images]
            path = "/generation/multiview-to-model"
        else:
            payload["input"] = images["front"]
            path = "/generation/image-to-model"
        return str(self._call("POST", path, json=payload)["task_id"])

    def balance(self) -> tuple[float, str]:
        """남은 잔액과 통화. 과금되지 않는 호출이라 키 확인에 쓴다."""
        d = self._call("GET", "/account/balance")
        if d.get("balance_amount") is not None:
            return float(d["balance_amount"]), str(d.get("currency") or "USD")
        return float(d["balance"]) * float(self._conf["usd_per_credit"]), "USD"

    def get_task(self, task_id: str) -> dict[str, Any]:
        """작업 상태."""
        return self._call("GET", f"/tasks/{task_id}")

    def download(self, url: str, dest: Path) -> Path:
        """결과 파일을 받는다 (서명된 주소라 API 키를 보내지 않는다)."""
        try:
            r = self._client().get(url)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise TripoError(f"만든 3D 파일을 내려받지 못했습니다 ({type(e).__name__}).") from e
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(r.content)
        return dest

    def wait(self, task_id: str) -> TripoResult:
        """끝날 때까지 상태를 확인한다. 간격은 점점 늘리고 전체 시간 제한을 둔다."""
        c = self._conf
        start = self._clock()
        delay = float(c["poll_start_s"])
        errors = 0
        while True:
            try:
                t = self.get_task(task_id)
                errors = 0
            except TripoError as e:
                errors += 1  # 잠깐의 통신 오류로 이미 과금된 작업을 버리지 않는다
                if errors >= 5:
                    raise TripoError(e.message_ko, task_id=task_id, maybe_charged=True) from e
                t = {}
            status = t.get("status")
            if status == "success":
                url = (t.get("output") or {}).get("model_url")
                if not url:
                    raise TripoError("Tripo 결과에 3D 파일이 없습니다.", task_id=task_id, maybe_charged=True)
                credits = t.get("credits_consumed")
                return TripoResult(task_id, url, None if credits is None else float(credits))
            if status in ("failed", "cancelled", "banned", "expired"):
                raise TripoError("Tripo가 3D를 만들지 못했습니다.", task_id=task_id)
            if self._clock() - start + delay > float(c["timeout_s"]):
                raise TripoError(
                    f"Tripo 작업이 {float(c['timeout_s']) / 60:g}분 안에 끝나지 않았습니다 (작업 번호 {task_id}).",
                    task_id=task_id,
                    maybe_charged=True,
                )
            self._sleep(delay)
            delay = min(delay * 1.5, float(c["poll_max_s"]))
