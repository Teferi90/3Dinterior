"""`interior3d` 명령줄 진입점. 하위 명령은 각 모듈 작업에서 추가한다 (docs/architecture.md)."""

import sys


def main() -> int:
    """하위 명령이 아직 없으므로 안내만 출력한다."""
    print("interior3d: 아직 구현된 명령이 없습니다. docs/roadmap.md를 참고하세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
