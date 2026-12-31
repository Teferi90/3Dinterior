"""⑧ 프로젝트 관리자: 장부, 작업 기록, 단계 실행, 변경 적용 (docs/modules/08-project-manager.md)."""

from interior3d.project.catalog import AssetCatalog, DictCatalog, LibraryCatalog
from interior3d.project.changes import ChangeRejected, NoChanges
from interior3d.project.manager import (
    LedgerCorrupted,
    ProjectError,
    ProjectInfo,
    ProjectManager,
    ProjectStatus,
    RunResult,
    StageView,
    ledger_problems,
)
from interior3d.project.modules import AssembleResult, PipelineModules, RenderResult, StageError

__all__ = [
    "AssembleResult",
    "AssetCatalog",
    "ChangeRejected",
    "DictCatalog",
    "LedgerCorrupted",
    "LibraryCatalog",
    "NoChanges",
    "PipelineModules",
    "ProjectError",
    "ProjectInfo",
    "ProjectManager",
    "ProjectStatus",
    "RenderResult",
    "RunResult",
    "StageError",
    "StageView",
    "ledger_problems",
]
