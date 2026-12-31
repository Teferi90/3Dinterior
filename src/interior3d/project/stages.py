"""단계 정의와 화면 안내 문구 (docs/modules/08-project-manager.md 3장)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

StageKind = Literal["human", "system", "mixed"]


@dataclass(frozen=True)
class StageDef:
    """단계 하나."""

    id: str
    name_ko: str
    kind: StageKind
    todo_ko: str  # 이 단계를 할 차례일 때 안내
    after_ko: str  # 이 단계가 끝난 뒤 안내 ({n}은 단계마다 채움)


STAGES: tuple[StageDef, ...] = (
    StageDef(
        "upload",
        "도면 올리기",
        "mixed",
        "도면 파일(DWG 또는 DXF)을 올려 주세요.",
        "[도면 읽기]를 눌러 주세요.",
    ),
    StageDef(
        "parse", "도면 읽기", "system", "[도면 읽기]를 눌러 주세요.", "도면 읽기 경고 {n}건을 확인해 주세요."
    ),
    StageDef(
        "review_warnings",
        "경고 확인",
        "human",
        "최종 평면과 경고 {n}건을 확인한 뒤 [확인함]을 눌러 주세요.",
        "가구 지정과 에셋 준비 상태를 확인해 주세요.",
    ),
    StageDef(
        "assets",
        "가구·마감 지정, 에셋 준비",
        "mixed",
        "가구 {n}개에 에셋을 지정하거나 [회색 상자로 둠]을 눌러 주세요.",
        "투시도 시점을 정해 주세요.",
    ),
    StageDef(
        "cameras",
        "시점 정하기",
        "human",
        "투시도 시점을 1개 이상 정한 뒤 [확인함]을 눌러 주세요.",
        "[미리보기]를 눌러 주세요.",
    ),
    StageDef(
        "assemble", "3D 장면 만들기", "system", "[미리보기]를 눌러 주세요.", "미리보기를 만들고 있습니다."
    ),
    StageDef("preview", "미리보기", "system", "[미리보기]를 눌러 주세요.", "[투시도 만들기]를 눌러 주세요."),
    StageDef(
        "render", "투시도 만들기", "system", "[투시도 만들기]를 눌러 주세요.", "투시도 결과를 확인해 주세요."
    ),
    StageDef(
        "review_result",
        "결과 확인",
        "human",
        "투시도를 확인하고 [승인]을 눌러 주세요.",
        "상담에 쓸 수 있습니다.",
    ),
)

STAGE_IDS: tuple[str, ...] = tuple(s.id for s in STAGES)
BY_ID: dict[str, StageDef] = {s.id: s for s in STAGES}
#: confirm으로 넘기는 단계
CONFIRMABLE = ("review_warnings", "assets", "cameras", "review_result")
#: 같은 단계 연속 실패가 이 횟수면 관리자 문의 안내 (PROJ-011)
MAX_FAILS = 3


def failed_action(stage_id: str, attempts: int) -> str:
    """실패한 단계의 다음 할 일 안내."""
    if attempts >= MAX_FAILS:
        return f"[{BY_ID[stage_id].name_ko}] 단계가 {attempts}번 연속 실패했습니다. 관리자에게 문의해 주세요."
    return f"원인을 확인한 뒤 [{BY_ID[stage_id].name_ko}부터 다시]를 눌러 주세요."


def outdated_action(stage_id: str) -> str:
    """앞 단계가 바뀌어 다시 해야 하는 단계의 안내."""
    return f"앞 단계가 바뀌어 [{BY_ID[stage_id].name_ko}]를 다시 해야 합니다. [실행]을 눌러 주세요."


def index(stage_id: str) -> int:
    """단계 순서 (0부터). 모르는 단계면 ValueError."""
    try:
        return STAGE_IDS.index(stage_id)
    except ValueError:
        raise ValueError(f"모르는 단계입니다: {stage_id}") from None
