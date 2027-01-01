"""`interior3d asset ...` 명령 (②)."""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable
from pathlib import Path

from interior3d.asset_gen import excel
from interior3d.asset_gen.generator import VIEW_KO, AssetGenerator, GenerationError, GenResult
from interior3d.asset_gen.intake import IntakeRejected, list_photos
from interior3d.asset_gen.secret_input import read_secret
from interior3d.asset_gen.tripo_client import TripoClient, TripoError
from interior3d.common.settings import get_settings, write_dotenv
from interior3d.common.warnings import Notice
from interior3d.library import LibraryError


def _gen() -> AssetGenerator:
    return AssetGenerator.from_settings(get_settings())


def _sizes(text: str) -> list[float]:
    try:
        return [float(v) for v in re.split(r"[x×*,]", text)]
    except ValueError:
        raise argparse.ArgumentTypeError("치수는 2200x950x820 처럼 적어 주세요") from None


def _show_front(g: AssetGenerator, code: str) -> None:
    """정면 확인 화면 위치. 화면을 못 만들어도 이미 끝난 생성·회전은 성공으로 둔다."""
    try:
        print(f"  정면 방향 확인: {g.front_check(code)}")
    except (OSError, ValueError) as e:
        print(f"  정면 확인 화면은 만들지 못했습니다 ({e}). interior3d asset front {code} 로 다시 해 주세요.")


def _report(results: list[GenResult], gen: AssetGenerator | None = None) -> int:
    library = gen.library if gen is not None else None
    for r in results:
        head = r.intake_id or r.code
        print(f"{head}: " + (f"검수 대기로 등록 → {r.code}" if r.ok else "실패"))
        for n in r.notices:
            print(f"  [{n.code}] {n.message_ko}")
        if r.ok and r.code and library is not None and (a := library.get(r.code)).file("raw"):
            print(f"  Tripo가 준 원본: {a.file('raw')}")
            print(f"  정리한 모델: {a.file('model')}")
            if gen is not None:
                _show_front(gen, r.code)
    print(
        f"모두 {len(results)}건, 성공 {sum(r.ok for r in results)}건, 비용 ${sum(r.cost_usd for r in results):.2f}"
    )
    return 0 if all(r.ok for r in results) else 1


def _template(a: argparse.Namespace) -> int:
    path = Path(a.path)
    if path.is_dir():
        path = path / excel.FILE_NAME
    if path.exists():
        print(f"이미 파일이 있습니다: {path}")
        return 2
    print(f"양식: {excel.write_template(path, _gen().library.category_ko)}")
    return 0


def _intake_excel(a: argparse.Namespace) -> int:
    g = _gen()
    rows = excel.read_excel(Path(a.excel), Path(a.photos), g.intake, g.library.category_ko)
    if a.commit:
        excel.commit_rows(rows, g.intake)
    for r in rows:
        state = f"접수 {r.intake_id}" if r.intake_id else ("정상" if r.ok else "문제")
        print(f"{r.row}번째 줄 {r.name_ko or '(이름 없음)'}: {state}")
        for m in r.messages():
            print(f"  {m}")
    good = sum(r.ok for r in rows)
    print(f"모두 {len(rows)}줄, 정상 {good}줄, 문제 {len(rows) - good}줄")
    if not a.commit and good:
        print("정상인 줄을 접수하려면 --commit을 붙여 다시 실행해 주세요.")
    return 0 if good == len(rows) else 1


def _show_check(photos: dict[str, Path], notices: list[Notice]) -> None:
    for n in notices:
        print(f"  [{n.code}] {n.message_ko}")
    names = ", ".join(f"{VIEW_KO[v]} {p.name}" for v, p in photos.items())
    print(f"  Tripo에 보낼 사진: {names}")
    print(
        f"  만들기 전에 이 폴더에서 제품 전체가 보이는지 확인해 주세요: {next(iter(photos.values())).parent}"
    )


def _texture(g: AssetGenerator, a: argparse.Namespace) -> None:
    """이번 실행에만 쓸 재질 품질."""
    if a.texture:
        g.settings["tripo"]["texture_quality"] = a.texture


def _add_texture(sp: argparse.ArgumentParser) -> None:
    sp.add_argument(
        "--texture",
        choices=["standard", "detailed", "extreme"],
        help="재질 품질: standard=보통, detailed=HD(+$0.10), extreme=8K(+$0.20)",
    )


def _generate(a: argparse.Namespace) -> int:
    g = _gen()
    if not a.intake and not a.all_pending:
        print("--intake 접수번호 또는 --all-pending을 넣어 주세요.")
        return 2
    _texture(g, a)
    ids = a.intake or g.intake.pending()
    if a.dry_run:
        rows = g.estimate(ids)
        for e in rows:
            note = "정보 부족" if e.problems else (e.mode or "외부 비용 없음")
            print(f"{e.intake_id} {e.name_ko}: ${e.usd:.2f} ({note})")
        for e in rows:
            if e.kind == "furniture" and not e.problems:
                _show_check(*g.check_intake(e.intake_id))
        print(f"예상 비용 합계 ${sum(e.usd for e in rows):.2f} ({len(rows)}건, 실제 호출 없음)")
        return 0
    return _report(g.generate(ids), g)


def _tripo_check(a: argparse.Namespace) -> int:
    get_settings.cache_clear()
    amount, currency = TripoClient(get_settings()).balance()
    print(f"Tripo에 연결됐습니다. 잔액 {amount:.2f} {currency} (확인은 무료)")
    return 0


def _tripo_key(a: argparse.Namespace) -> int:
    s = get_settings()
    value = read_secret(
        "Tripo API 키를 붙여 넣고 Enter (화면에는 *로 보이거나 아무것도 안 보입니다): "
    ).strip()
    write_dotenv(s.home / ".env", s["tripo"]["api_key_env"], value)
    print(f"키를 이 PC의 {s.home / '.env'} 에만 저장했습니다. 이 파일은 Git에 올라가지 않습니다.")
    return _tripo_check(a)


def _regen(a: argparse.Namespace) -> int:
    g = _gen()
    _texture(g, a)
    if a.dry_run:
        photos, notices = g.check_asset(a.code, a.use)
        _show_check(photos, notices)
        print(f"예상 비용 ${g.unit_cost():.2f} (실제 호출 없음)")
        return 0
    return _report([g.regenerate(a.code, a.reason, a.use)], g)


def _rebuild(a: argparse.Namespace) -> int:
    _gen().rebuild_asset(a.code)
    print(f"{a.code}를 받아 둔 원본으로 다시 정리했습니다 (비용 없음).")
    return 0


def _front(a: argparse.Namespace) -> int:
    print(f"정면 방향 확인 화면: {_gen().front_check(a.code)}")
    print("이 파일을 열어 사진과 같은 쪽을 보는 그림을 찾아 주세요 (비용 없음).")
    return 0


def _rotate(a: argparse.Namespace) -> int:
    g = _gen()
    g.rotate_asset(a.code, a.degrees)
    print(f"{a.code}를 {a.degrees}도 돌렸습니다.")
    _show_front(g, a.code)
    return 0


def _resize(a: argparse.Namespace) -> int:
    _gen().resize_asset(a.code, a.size)
    print(f"{a.code}의 치수를 고쳤습니다.")
    return 0


def _color(a: argparse.Namespace) -> int:
    _gen().set_variant_color(a.code, a.variant, a.hex)
    print(f"{a.code}의 {a.variant} 색을 {a.hex.upper()}로 정했습니다.")
    return 0


def _finish(a: argparse.Namespace) -> int:
    g = _gen()
    data = {
        "kind": "finish", "category": a.category, "name_ko": a.name, "tile_mm": a.tile,
        "gloss": a.gloss, "maker": a.maker, "model_name": a.model, "code": a.code,
    }  # fmt: skip
    src = Path(a.photos)
    photos = list_photos(src) if src.is_dir() else [src]
    return _report(g.generate([g.intake.create(data, photos)]))


def _paint(a: argparse.Namespace) -> int:
    g = _gen()
    data = {"kind": "paint", "name_ko": a.name, "color_hex": a.hex, "gloss": a.gloss, "code": a.code}
    return _report(g.generate([g.intake.create(data)]))


def _guard(func: Callable[[argparse.Namespace], int]) -> Callable[[argparse.Namespace], int]:
    def wrapped(a: argparse.Namespace) -> int:
        try:
            return func(a)
        except IntakeRejected as e:
            for p in e.problems:
                print(f"[{p.code}] {p.message_ko}")
        except GenerationError as e:
            print(f"[{e.notice.code}] {e.notice.message_ko}")
        except TripoError as e:
            print(e.message_ko)
        except LibraryError as e:
            print(e.message_ko)
        except KeyError as e:
            print(f"접수 번호를 찾을 수 없습니다: {e.args[0]}")
        except PermissionError:
            print(
                "파일이 다른 프로그램에서 열려 있습니다. 3D 뷰어, 사진 앱, 탐색기 창을 닫고 "
                "다시 실행해 주세요."
            )
        except (OSError, ValueError) as e:
            print(f"실행하지 못했습니다: {e}")
        return 2

    return wrapped


def register(sub: argparse._SubParsersAction) -> None:
    """`asset` 하위 명령을 붙인다."""
    p = sub.add_parser("asset", help="에셋 접수와 생성 (②)")
    ps = p.add_subparsers(dest="asset_command", metavar="<작업>", required=True)

    def add(name: str, func: Callable[[argparse.Namespace], int], help_ko: str) -> argparse.ArgumentParser:
        sp = ps.add_parser(name, help=help_ko)
        sp.set_defaults(func=_guard(func))
        return sp

    add("excel-template", _template, "엑셀 일괄 등록 양식 만들기").add_argument("path", help="파일 또는 폴더")
    sp = add("intake-excel", _intake_excel, "엑셀 일괄 등록 검사·접수")
    sp.add_argument("excel")
    sp.add_argument("--photos", required=True, help="제품별 사진 폴더가 모여 있는 폴더")
    sp.add_argument("--commit", action="store_true", help="정상인 줄을 접수")
    add("tripo-key", _tripo_key, "Tripo API 키를 이 PC에 저장하고 확인 (비용 없음)")
    add("tripo-check", _tripo_check, "Tripo 연결과 잔액 확인 (비용 없음)")
    sp = add("gen", _generate, "접수한 에셋 만들기 (가구는 Tripo 비용이 듦)")
    sp.add_argument("--intake", nargs="+", metavar="ID")
    sp.add_argument("--all-pending", action="store_true")
    sp.add_argument("--dry-run", action="store_true", help="호출 없이 예상 비용과 보낼 사진만")
    _add_texture(sp)
    sp = add("regen", _regen, "가구 다시 만들기 (Tripo 비용이 듦)")
    sp.add_argument("code")
    sp.add_argument("--reason", required=True)
    sp.add_argument(
        "--use",
        choices=["auto", "front", "45"],
        default="auto",
        help="보낼 사진: auto=옆·뒷면이 있으면 여러 장, 없으면 45도 1장, 그것도 없으면 정면 1장. front=정면만, 45=45도만",
    )
    sp.add_argument("--dry-run", action="store_true", help="호출 없이 보낼 사진과 비용만 확인")
    _add_texture(sp)
    add("rebuild", _rebuild, "받아 둔 3D 원본으로 모델·썸네일 다시 만들기 (비용 없음)").add_argument("code")
    add("front", _front, "3D의 정면이 맞는지 사진과 비교하는 화면 만들기 (비용 없음)").add_argument("code")
    sp = add("rotate", _rotate, "정면 방향 돌리기 (비용 없음)")
    sp.add_argument("code")
    sp.add_argument("degrees", type=int, choices=[90, 180, 270])
    sp = add("resize", _resize, "치수 고치기 (비용 없음)")
    sp.add_argument("code")
    sp.add_argument("size", type=_sizes, help="가구 2200x950x820, 마감재 600x600")
    sp = add("color", _color, "색상 변형의 색 정하기")
    sp.add_argument("code")
    sp.add_argument("variant", help="색상 이름 또는 id")
    sp.add_argument("hex", help="#RRGGBB")
    sp = add("finish", _finish, "마감재 한 건 등록")
    sp.add_argument("photos", help="샘플 사진 또는 사진 폴더")
    sp.add_argument("--category", required=True, help="floor, wall, tile, film, ceiling")
    sp.add_argument("--name", required=True)
    sp.add_argument("--tile", required=True, type=_sizes, help="무늬 실제 크기 mm (예: 600x600)")
    sp.add_argument("--gloss", choices=["glossy", "satin", "matte"])
    sp.add_argument("--maker")
    sp.add_argument("--model")
    sp.add_argument("--code")
    sp = add("paint", _paint, "페인트 한 건 등록")
    sp.add_argument("--name", required=True)
    sp.add_argument("--hex", required=True)
    sp.add_argument("--gloss", choices=["glossy", "satin", "matte"])
    sp.add_argument("--code")
