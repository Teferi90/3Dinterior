"""3D의 정면이 맞는지 사람이 한눈에 고르는 화면: 제품 사진 + 네 방향 그림 (FR-7)."""

from __future__ import annotations

import base64
import html
import io
from collections.abc import Mapping
from pathlib import Path

import trimesh
from PIL import Image, ImageOps

from interior3d.asset_gen import geometry
from interior3d.asset_gen.thumbnail import render

TURNS = (0, 90, 180, 270)
_ELEVATION = 20.0
_PX = 360
_PHOTO_KO = {"front": "정면 사진", "45": "45도 사진"}
_CSS = """body{font-family:"Malgun Gothic","Apple SD Gothic Neo",sans-serif;margin:24px;color:#222}
section{display:flex;flex-wrap:wrap;gap:16px}figure{margin:0;width:360px;border:1px solid #ccc;padding:8px}
figure.now{border:3px solid #1a6fd4}img{width:100%;height:240px;object-fit:contain}code{background:#f2f2f2}"""


def _figure(img: Image.Image, caption: str, css: str = "") -> str:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=88)
    data = base64.b64encode(buf.getvalue()).decode("ascii")
    return (
        f'<figure class="{css}"><img alt="" src="data:image/jpeg;base64,{data}">'
        f"<figcaption>{caption}</figcaption></figure>"
    )


def front_views(meshes: list[trimesh.Trimesh]) -> dict[int, Image.Image]:
    """{돌리는 각도: 그만큼 돌렸을 때 정면에서 본 그림}."""
    return {
        t: render(geometry.transform(meshes, geometry.rotation_z(t)), _PX, azimuth=0.0, elevation=_ELEVATION)
        for t in TURNS
    }


def write_page(
    path: Path, code: str, name_ko: str, photos: Mapping[str, Path], meshes: list[trimesh.Trimesh]
) -> Path:
    """확인 화면을 그림까지 담은 HTML 파일 하나로 쓴다."""
    shots = []
    for view, label in _PHOTO_KO.items():
        if view in photos:
            with Image.open(photos[view]) as im:
                img = ImageOps.exif_transpose(im).convert("RGB")
            img.thumbnail((720, 720))
            shots.append(_figure(img, label))
    views = []
    for turn, img in front_views(meshes).items():
        if turn == 0:
            views.append(_figure(img, "<b>지금 정면</b><br>이 그림이 앞면이면 그대로 두면 됩니다.", "now"))
        else:
            cmd = f"interior3d asset rotate {html.escape(code)} {turn}"
            views.append(_figure(img, f"이 그림이 앞면이면 실행할 명령 (무료):<br><code>{cmd}</code>"))
    title = f"{html.escape(code)} {html.escape(name_ko)} 정면 확인"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'<!doctype html><html lang="ko"><meta charset="utf-8"><title>{title}</title><style>{_CSS}</style>'
        f"<h1>{title}</h1><h2>제품 사진</h2><section>{''.join(shots)}</section>"
        f"<h2>3D 모델: 제품의 앞면이 보이는 그림을 찾아 주세요</h2><section>{''.join(views)}</section></html>",
        encoding="utf-8",
    )
    return path
