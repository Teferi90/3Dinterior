"""`interior3d` 명령줄 진입점. 하위 명령은 각 모듈의 `cli.register(subparsers)`로 붙인다."""

from __future__ import annotations

import argparse
import importlib
import logging
import sys
from collections.abc import Sequence

from interior3d import __version__
from interior3d.common.settings import SettingsError

#: 하위 명령을 가진 모듈. 각 모듈은 `register(subparsers)` 함수를 둔다.
SUBCOMMAND_MODULES: tuple[str, ...] = (
    "interior3d.plan_parser.cli",
    "interior3d.scene_builder.cli",
    "interior3d.render_cloud.cli",
    "interior3d.project.cli",
    "interior3d.library.cli",
    "interior3d.asset_gen.cli",
)


def build_parser() -> argparse.ArgumentParser:
    """전체 명령줄 해석기를 만든다."""
    parser = argparse.ArgumentParser(
        prog="interior3d",
        description="인테리어 CAD→3D 자동화 도구 (1단계 PoC)",
    )
    parser.add_argument("--version", action="version", version=f"interior3d {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="자세한 기록 출력")
    sub = parser.add_subparsers(dest="command", metavar="<명령>")
    for name in SUBCOMMAND_MODULES:
        importlib.import_module(name).register(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """명령을 실행하고 종료 코드를 돌려준다."""
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except SettingsError as e:
        print(e.message_ko, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
