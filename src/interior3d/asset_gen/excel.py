"""엑셀 일괄 등록: 양식 만들기와 읽기 (FR-A3, FR-A4)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from interior3d.asset_gen.intake import (
    IntakeRejected,
    IntakeStore,
    Problem,
    blocking,
    guess_views,
    list_photos,
)

COLUMNS = (
    "사진폴더", "종류", "분류", "이름", "가로", "깊이", "높이",
    "무늬가로", "무늬세로", "광택", "메이커", "모델명", "색상",
)  # fmt: skip
KIND_KO = {"가구": "furniture", "마감재": "finish", "페인트": "paint"}
GLOSS_KO = {"유광": "glossy", "반광": "satin", "무광": "matte"}
SHEET = "에셋등록"
FILE_NAME = "에셋_일괄등록.xlsx"
_HEX = re.compile(r"#[0-9A-Fa-f]{6}")
#: 문제 칸(field) → 엑셀 칸 이름
_FIELD_KO = {
    "kind": "종류", "category": "분류", "name_ko": "이름", "photos": "사진폴더", "gloss": "광택",
    "size_mm": "가로·깊이·높이", "size_mm[0]": "가로", "size_mm[1]": "깊이", "size_mm[2]": "높이",
    "tile_mm": "무늬가로·무늬세로", "tile_mm[0]": "무늬가로", "tile_mm[1]": "무늬세로", "color_hex": "색상",
}  # fmt: skip


@dataclass
class RowResult:
    """엑셀 한 줄의 검사 결과."""

    row: int
    name_ko: str
    data: dict[str, Any]
    photos: list[Path] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    intake_id: str | None = None

    @property
    def ok(self) -> bool:
        """접수할 수 있는 줄인가."""
        return not blocking(self.problems)

    def messages(self) -> list[str]:
        """`3번째 줄 [높이] …` 형식의 안내."""
        return [f"{self.row}번째 줄 [{column_of(p.field)}] {p.message_ko}" for p in self.problems]


def column_of(field_name: str) -> str:
    """문제 칸의 엑셀 칸 이름."""
    return "색상" if field_name.startswith("variants") else _FIELD_KO.get(field_name, field_name)


def write_template(path: Path, category_ko: Mapping[str, str]) -> Path:
    """빈 양식을 만든다. 종류·분류·광택은 목록에서 고른다."""
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    ws.append(COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDE7F3")
        ws.column_dimensions[c.column_letter].width = 22 if c.value in ("사진폴더", "이름", "색상") else 13
    ws.freeze_panes = "A2"
    lists = wb.create_sheet("목록")
    for i, values in enumerate((list(KIND_KO), list(category_ko.values()), list(GLOSS_KO)), start=1):
        for r, v in enumerate(values, start=1):
            lists.cell(row=r, column=i, value=v)
        letter = "ABC"[i - 1]
        dv = DataValidation(
            type="list", formula1=f"목록!${letter}$1:${letter}${len(values)}", allow_blank=True
        )
        dv.error = "목록에서 골라 주세요."
        dv.showErrorMessage = True
        ws.add_data_validation(dv)
        col = ws.cell(row=1, column=COLUMNS.index(("종류", "분류", "광택")[i - 1]) + 1).column_letter
        dv.add(f"{col}2:{col}1000")
    lists.sheet_state = "hidden"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def _text(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return unicodedata.normalize("NFC", str(v)).strip() if v is not None else ""


def _num(v: Any) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v
    s = _text(v).replace(",", "").removesuffix("mm").strip()
    try:
        return float(s) if s else None
    except ValueError:
        return None


def _find_folder(root: Path, name: str) -> Path | None:
    """이름이 같은 사진 폴더 (한글 조합 방식 차이는 무시, root 바로 아래만)."""
    if not root.is_dir():
        return None
    return next((p for p in root.iterdir() if p.is_dir() and _text(p.name) == name), None)


def _row_data(cell: Mapping[str, Any], store: IntakeStore, category_ko: Mapping[str, str]) -> dict[str, Any]:
    by_ko = {v: k for k, v in category_ko.items()}
    cat_text = _text(cell["분류"])
    cat = by_ko.get(cat_text) or (cat_text if cat_text in category_ko else None)
    kind_text = _text(cell["종류"])
    kind = KIND_KO.get(kind_text)
    if not kind_text and cat:  # 종류를 비워도 분류로 알 수 있음
        kind = next((k for k, cats in store.categories.items() if cat in cats), None)
    d: dict[str, Any] = {"kind": kind, "category": cat, "name_ko": _text(cell["이름"])}
    for key, col in (("maker", "메이커"), ("model_name", "모델명")):
        if _text(cell[col]):
            d[key] = _text(cell[col])
    gloss = _text(cell["광택"])
    if gloss:
        d["gloss"] = GLOSS_KO.get(gloss, gloss)
    colors = [c.strip() for c in re.split(r"[,、，]", _text(cell["색상"])) if c.strip()]
    if kind == "furniture":
        d["size_mm"] = [_num(cell[c]) for c in ("가로", "깊이", "높이")]
        variants = []
        for i, c in enumerate(colors):
            hx = _HEX.search(c)
            name = _HEX.sub("", c).strip(" ()") or c
            variants.append(
                {"name_ko": name, "color_hex": hx.group().upper() if hx else None, "default": i == 0}
            )
        if variants:
            d["variants"] = variants
    elif kind == "finish":
        d["tile_mm"] = [_num(cell[c]) for c in ("무늬가로", "무늬세로")]
    elif kind == "paint":
        hx = _HEX.search(_text(cell["색상"]))
        d["color_hex"] = hx.group().upper() if hx else None
    return d


def read_excel(
    path: Path, photo_root: Path, store: IntakeStore, category_ko: Mapping[str, str]
) -> list[RowResult]:
    """엑셀을 읽어 줄마다 검사한다. 아직 접수하지 않는다."""
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[SHEET] if SHEET in wb.sheetnames else wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
        head = [_text(v) for v in next(rows, ())]
        missing = [c for c in ("사진폴더", "분류", "이름") if c not in head]
        if missing:
            raise ValueError(
                f"엑셀 첫 줄에 칸 이름이 없습니다: {', '.join(missing)}. 양식을 다시 내려받아 주세요."
            )
        out = []
        for number, values in enumerate(rows, start=2):
            cell = dict.fromkeys(COLUMNS)
            cell.update(zip(head, values, strict=False))
            if not any(_text(cell[c]) for c in COLUMNS):
                continue
            data = _row_data(cell, store, category_ko)
            res = RowResult(number, data["name_ko"], data)
            folder_name = _text(cell["사진폴더"])
            folder = _find_folder(Path(photo_root), folder_name) if folder_name else None
            if folder is not None:
                res.photos = list_photos(folder)
            is_finish = data["kind"] == "finish"
            views = ["sample"] * len(res.photos) if is_finish else guess_views([p.name for p in res.photos])
            data["photos"] = [{"file": p.name, "view": v} for p, v in zip(res.photos, views, strict=True)]
            res.problems = store.validate(data)
            if data["kind"] != "paint" and folder is None:
                res.problems = [p for p in res.problems if p.field != "photos"]
                text = (
                    f"사진 폴더를 찾을 수 없습니다: {folder_name}"
                    if folder_name
                    else "사진 폴더 이름을 넣어 주세요."
                )
                res.problems.insert(0, Problem("photos", text))
            out.append(res)
        return out
    finally:
        wb.close()


def commit_rows(rows: list[RowResult], store: IntakeStore) -> list[str]:
    """정상인 줄만 접수하고 접수 번호를 돌려준다."""
    ids = []
    for r in rows:
        if not r.ok or r.intake_id:
            continue
        try:
            r.intake_id = store.create(r.data, r.photos, source="excel")
        except IntakeRejected as e:
            r.problems = e.problems
            continue
        ids.append(r.intake_id)
    return ids
