"""`interior3d library ...` 명령 (③)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable

from interior3d.common.settings import get_settings
from interior3d.library.defaults import register_defaults
from interior3d.library.store import STATUS_KO, Asset, Library, LibraryError


def _lib() -> Library:
    return Library.from_settings(get_settings())


def _size_text(a: Asset) -> str:
    if a.size_mm:
        return "×".join(f"{v:g}" for v in a.size_mm) + " mm"
    if "finish" in a.data:
        f = a.data["finish"]
        return f"무늬 {f['tile_width']:g}×{f['tile_height']:g} mm"
    return a.data.get("paint", {}).get("color_hex", "")


def _init(_a: argparse.Namespace) -> int:
    lib = _lib()
    added = register_defaults(lib)
    print(f"라이브러리: {lib.root}")
    print("기본 에셋을 등록했습니다: " + ", ".join(added) if added else "기본 에셋이 이미 있습니다.")
    return 0


def _list(a: argparse.Namespace) -> int:
    lib = _lib()
    found = lib.search(a.kind, a.category, a.text, None if a.status == "all" else a.status)
    for x in found:
        cat = lib.category_ko.get(x.category or "", x.category or "-")
        print(f"{x.code:<16} [{STATUS_KO[x.status]}] {x.name_ko}  ({cat}, {_size_text(x)})")
    print(f"모두 {len(found)}개")
    return 0


def _show(a: argparse.Namespace) -> int:
    x = _lib().get(a.code)
    print(f"폴더: {x.folder}")
    print(json.dumps(x.data, ensure_ascii=False, indent=2))
    return 0


def _approve(a: argparse.Namespace) -> int:
    _lib().approve(a.code, by=a.by)
    print(f"{a.code}를 승인했습니다.")
    return 0


def _reject(a: argparse.Namespace) -> int:
    _lib().reject(a.code, a.reason)
    print(f"{a.code}를 반려했습니다: {a.reason}")
    return 0


def _retire(a: argparse.Namespace) -> int:
    _lib().retire(a.code)
    print(f"{a.code}를 폐기했습니다. 이미 만든 장면의 기록은 남아 있습니다.")
    return 0


def _verify(_a: argparse.Namespace) -> int:
    problems = _lib().verify()
    for p in problems:
        print(p.message_ko)
    print(f"문제 {len(problems)}건" if problems else "문제가 없습니다.")
    return 1 if problems else 0


def _reindex(_a: argparse.Namespace) -> int:
    print(f"에셋 {_lib().reindex()}개로 색인을 다시 만들었습니다.")
    return 0


def _guard(func: Callable[[argparse.Namespace], int]) -> Callable[[argparse.Namespace], int]:
    def wrapped(a: argparse.Namespace) -> int:
        try:
            return func(a)
        except LibraryError as e:
            print(e.message_ko)
            return 2

    return wrapped


def register(sub: argparse._SubParsersAction) -> None:
    """`library` 하위 명령을 붙인다."""
    p = sub.add_parser("library", help="에셋 라이브러리 (③)")
    ps = p.add_subparsers(dest="library_command", metavar="<작업>", required=True)

    def add(name: str, func: Callable[[argparse.Namespace], int], help_ko: str) -> argparse.ArgumentParser:
        sp = ps.add_parser(name, help=help_ko)
        sp.set_defaults(func=_guard(func))
        return sp

    add("init", _init, "라이브러리 폴더와 기본 에셋 만들기")
    sp = add("list", _list, "에셋 목록")
    sp.add_argument("--kind", choices=["furniture", "finish", "paint"])
    sp.add_argument("--category")
    sp.add_argument("--text", help="이름·메이커·모델명에 들어 있는 글자")
    sp.add_argument("--status", default="all", choices=["all", *STATUS_KO])
    add("show", _show, "에셋 하나 자세히").add_argument("code")
    sp = add("approve", _approve, "검수 대기 에셋 승인")
    sp.add_argument("code")
    sp.add_argument("--by", default="cli", help="승인한 사람")
    sp = add("reject", _reject, "검수 대기 에셋 반려")
    sp.add_argument("code")
    sp.add_argument("--reason", required=True)
    add("retire", _retire, "승인된 에셋 폐기").add_argument("code")
    add("verify", _verify, "파일 누락·형식·색인 검사")
    add("reindex", _reindex, "검색 색인 다시 만들기")
