"""Blender 안에서 도는 테스트 실행기 (pytest 없이).

    blender --background --factory-startup --python-exit-code 1 --python tests/blender/run_tests.py
    <bpy가 설치된 python> tests/blender/run_tests.py          (PyPI bpy, README 참고)

`-- -k 이름` 으로 이름에 그 글자가 들어간 테스트만 돌린다.
"""

from __future__ import annotations

import importlib
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(HERE)]


def main(argv: list[str]) -> int:
    """tests/blender/test_*.py 의 test_* 함수를 모두 돌린다."""
    key = argv[argv.index("-k") + 1] if "-k" in argv else ""
    failed, passed = [], 0
    for path in sorted(HERE.glob("test_*.py")):
        mod = importlib.import_module(path.stem)
        for name in sorted(n for n in dir(mod) if n.startswith("test_")):
            if key and key not in name:
                continue
            t0 = time.monotonic()
            try:
                getattr(mod, name)()
            except Exception:
                failed.append(f"{path.stem}::{name}")
                print(f"FAIL {path.stem}::{name}\n{traceback.format_exc()}")
            else:
                passed += 1
                print(f"ok   {path.stem}::{name} ({time.monotonic() - t0:.1f}s)")
    print(f"\n{passed} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    sys.exit(main(args))
