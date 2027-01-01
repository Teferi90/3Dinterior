"""Tripo에 보낼 사진 준비: 배경을 지울지 정하고, 제품이 잘려 나가지 않았는지 확인한다 (FR-2).

밝은 소파를 흰 배경에서 찍은 사진은 배경 제거가 몸통까지 지우고 쿠션만 남기는 일이 있다. 그래서 배경이 단색이면
사진을 그대로 쓰고, 지운 결과가 제품 치수와 맞지 않으면 원본 사진을 쓰면서 알린다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from interior3d.asset_gen.background import BackgroundRemover

_MAX_SIDE = 2048  # Tripo 업로드 한도(20MB) 안에 들어오게
_WEAK_EDGE = 16  # 경계 안팎 색 차이(0~255)가 이보다 작으면 흐린 경계
_MAX_WEAK_EDGES = 0.2
_PLAIN_TOLERANCE = 14  # 가장자리 색이 이만큼(0~255) 안에서 고르면 단색 배경


@dataclass(frozen=True)
class Prepared:
    """보낼 사진. kept_original이면 배경 제거를 믿을 수 없어 원본을 쓴 것."""

    path: Path
    method: str  # kept | transparent | plain | removed | original
    reason_ko: str | None = None

    @property
    def kept_original(self) -> bool:
        """배경 제거 결과를 버렸는가."""
        return self.method == "original"


def is_plain_background(img: Image.Image, tolerance: int = _PLAIN_TOLERANCE) -> bool:
    """사진 네 변의 색이 거의 같은가 (그림자·제품이 조금 걸친 것은 봐준다)."""
    a = np.asarray(img.convert("RGB").resize((200, 200), Image.Resampling.BILINEAR), dtype=int)
    edge = np.concatenate([a[:4].reshape(-1, 3), a[:, :4].reshape(-1, 3), a[:, -4:].reshape(-1, 3)])
    near = np.abs(edge - np.median(edge, axis=0)).max(axis=1) <= tolerance
    return bool(near.mean() >= 0.9)


def cutout_problem(cut: Image.Image, view: str, size_mm: Sequence[float]) -> str | None:
    """배경을 지운 사진에 제품 전체가 남았는지 치수와 비교한다. 문제가 있으면 이유."""
    alpha = np.asarray(cut.getchannel("A").resize((400, 400)), dtype=float) / 255.0
    ys, xs = np.nonzero(alpha > 0.5)
    if not len(xs):
        return "남은 것이 없습니다"
    sx, sy = cut.width / 400, cut.height / 400
    w, h = (np.ptp(xs) + 1) * sx, (np.ptp(ys) + 1) * sy
    if w * h < 0.06 * cut.width * cut.height:
        return "남은 부분이 사진에 비해 너무 작습니다"
    if (alpha > 0.5).sum() * sx * sy < 0.35 * w * h:
        return "군데군데만 남았습니다"
    width, depth, height = (float(v) for v in size_mm)
    if view == "45":
        across = along = (width + depth) * 0.75
    else:
        across, along = (width, depth) if view in ("front", "back") else (depth, width)
    # 정면에서 살짝 내려다본 사진까지 허용: 높이에 깊이가 더해져 보인다
    low, high = across / (height + 0.9 * along) / 1.35, across / height * 1.35
    if not low <= w / h <= high:
        return "남은 부분의 가로세로 비율이 제품 치수와 다릅니다"
    return None


def weak_edge_ratio(img: Image.Image, cut: Image.Image) -> float:
    """잘라낸 경계 중 안팎의 색이 거의 같은 비율. 크면 제품 한가운데를 잘랐을 가능성이 높다."""
    side = (400, max(8, round(400 * img.height / img.width)))
    rgb = np.asarray(img.convert("RGB").resize(side, Image.Resampling.BILINEAR), dtype=float)
    mask = np.asarray(cut.getchannel("A").resize(side, Image.Resampling.BILINEAR)) > 127
    weak = total = 0
    step = 3  # 경계에서 안팎으로 떨어져 비교하는 거리(px)
    for axis in (0, 1):
        m, c = np.moveaxis(mask, axis, 0), np.moveaxis(rgb, axis, 0)
        a, b = m[step : -step - 1], m[step + 1 : -step]
        crossing = a != b
        gap = np.abs(c[: -2 * step - 1] - c[2 * step + 1 :]).max(axis=-1)
        total += int(crossing.sum())
        weak += int((crossing & (gap < _WEAK_EDGE)).sum())
    return weak / total if total else 0.0


def prepare(
    src: Path, dest: Path, view: str, size_mm: Sequence[float], remover: BackgroundRemover | None
) -> Prepared:
    """src를 Tripo에 보낼 PNG(dest)로 만든다. remover가 없으면 배경을 그대로 둔다."""
    with Image.open(src) as im:
        img = ImageOps.exif_transpose(im)
        img.load()
    img.thumbnail((_MAX_SIDE, _MAX_SIDE), Image.Resampling.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if img.mode in ("RGBA", "LA", "P", "PA"):
        rgba = img.convert("RGBA")
        if rgba.getchannel("A").getextrema()[0] == 0:
            rgba.save(dest)
            return Prepared(dest, "transparent")
    rgb = img.convert("RGB")
    if remover is None:
        rgb.save(dest)
        return Prepared(dest, "kept")
    if is_plain_background(rgb):
        rgb.save(dest)
        return Prepared(dest, "plain")
    remover.remove(src, dest)
    with Image.open(dest) as cut:
        rgba = cut.convert("RGBA")
        why = cutout_problem(rgba, view, size_mm)
        if why is None and weak_edge_ratio(rgb, rgba) > _MAX_WEAK_EDGES:
            why = "제품과 배경의 색이 비슷해 일부가 함께 지워졌을 수 있습니다"
    if why is None:
        return Prepared(dest, "removed")
    rgb.save(dest)
    return Prepared(dest, "original", why)
