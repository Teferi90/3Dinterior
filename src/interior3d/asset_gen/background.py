"""배경 제거 (FR-2). 테스트는 `BackgroundRemover` 모양의 가짜로 바꾼다."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from PIL import Image, ImageOps


class BackgroundError(RuntimeError):
    """배경 제거를 할 수 없음."""

    def __init__(self, message_ko: str) -> None:
        super().__init__(message_ko)
        self.message_ko = message_ko


class BackgroundRemover(Protocol):
    """사진 → 배경이 투명한 PNG."""

    def remove(self, src: Path, dest: Path) -> Path:
        """src의 배경을 지워 dest(PNG)에 쓴다."""


class RembgRemover:
    """rembg(CPU). 처음 쓸 때 모델 파일(약 220MB)을 내려받는다."""

    def __init__(self, model: str = "birefnet-general-lite") -> None:
        self.model = model
        self._session: Any = None

    def remove(self, src: Path, dest: Path) -> Path:
        """배경 제거. 이미 배경이 투명한 사진은 그대로 쓴다."""
        with Image.open(src) as im:
            img = ImageOps.exif_transpose(im)
            img.load()
        dest.parent.mkdir(parents=True, exist_ok=True)
        if img.mode in ("RGBA", "LA") and img.getchannel("A").getextrema()[0] == 0:
            img.convert("RGBA").save(dest)
            return dest
        try:
            import rembg
        except ImportError as e:
            raise BackgroundError(
                '배경 제거 프로그램(rembg)이 설치되지 않았습니다. pip install -e ".[gen]" 을 실행해 주세요.'
            ) from e
        try:
            if self._session is None:
                self._session = rembg.new_session(self.model)
            rembg.remove(img.convert("RGB"), session=self._session).save(dest)
        except Exception as e:  # 모델 내려받기 실패, 메모리 부족 등
            raise BackgroundError(f"사진 배경을 지우지 못했습니다: {src.name} ({type(e).__name__})") from e
        return dest
