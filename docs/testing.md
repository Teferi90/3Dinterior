# 테스트 규칙과 테스트 자료

## 테스트 4단계

| 단계 | 폴더 | 실행 | 비용·시간 | 언제 |
|---|---|---|---|---|
| 단위(unit) | `tests/unit/<module>/` | `python -m pytest` | 무료, 1분 이내 | 매 변경 |
| Blender | `tests/blender/` | `blender --background --factory-startup --python-exit-code 1 --python tests/blender/run_tests.py` | 무료, 수 분 | ④ 장면 조립기, ⑤의 렌더 스크립트 |

Blender 설치 파일 사이트에 접속할 수 없는 클라우드 작업 환경에서는 PyPI의 `bpy` 패키지(Blender 5.2.x, Python 3.13 전용)를 별도 3.13 가상환경에 설치해 `tests/blender/`를 돌릴 수 있습니다 (`pip install "bpy>=5.2,<5.3"`). 이 경우 `run_tests.py`는 `blender` 실행 파일 없이 `python tests/blender/run_tests.py`로도 돌 수 있게 만듭니다. 최종 확인은 실제 Blender 5.2 LTS에서 합니다.
| 실제 서비스(live) | `tests/live/` | `python -m pytest -m live` | **돈이 듦** | 사람이 허락했을 때만 |
| 화면(e2e) | `tests/e2e/` | `python -m pytest tests/e2e` (Playwright) | 무료, 수 분 | ⑦ 운영 화면 |

- 모듈 지시서의 **AT(자동 테스트 통과 조건)** 는 각각 테스트 함수 하나 이상으로 만들고, 함수 이름이나 docstring에 AT 번호를 적습니다 (예: `def test_at03_door_on_wall():`). 그래야 어떤 조건이 통과했는지 추적할 수 있습니다
- **HC(사람 확인 기준)** 는 자동화하지 않습니다. 대신 사람이 바로 볼 수 있는 결과 파일(PNG, 보고서)을 만드는 명령을 PR에 적습니다
- 외부 서비스(Tripo, RunPod)는 단위 테스트에서 가짜 클라이언트로 바꿉니다. 가짜 응답은 `testdata/fixtures/`에 JSON으로 둡니다
- 실제 서비스 테스트는 1회 실행에 $2를 넘지 않게 만듭니다 (예: 에셋 1개 생성, 저해상도 렌더 1장)

## 테스트 자료 폴더 (`testdata/`)

```
testdata/
  README.md
  synthetic/            # 코드로 만든 가짜 도면·사진 (Git에 포함)
    dxf/                # tools/make_test_dxf.py가 생성. 케이스별 1파일
    expected/           # 각 DXF에 대한 기대 장면 명세 (골든 파일)
    photos/             # 단색 배경 단순 물체 사진 (작은 PNG)
  fixtures/             # 외부 API 가짜 응답 (Tripo 작업 상태, RunPod 응답 등)
  images/               # 비교 이미지 테스트용 작은 PNG
  samples/              # 실제 샘플 프로젝트 (Git 제외, 각자 PC에만)
    <project>/
      drawings/*.dwg
      photos/<제품폴더>/정면.jpg, 좌측.jpg ...
      에셋_일괄등록.xlsx
      reference/        # 기존 수작업 투시도, 작업 시간 기록
```

### 크기 제한

- Git에 넣는 테스트 파일 1개는 500KB 이하, `testdata/` 전체는 20MB 이하
- 실제 메이커 사진, 실제 DWG, GLB, .blend는 Git에 넣지 않습니다 (`samples/`는 `.gitignore`)

### 합성 도면 케이스 (`tools/make_test_dxf.py`가 만들 것)

모듈 1 작업에서 아래 케이스를 코드로 생성하는 스크립트를 먼저 만듭니다. 샘플 없이도 도면 해석기를 개발·검증할 수 있게 하기 위함입니다. 모든 케이스는 **회사의 실제 작도 방식**([도면 읽기 규칙 v0.5](layer-rules.md))을 흉내 냅니다: 벽은 `wall`·`목공` 레이어의 열린 선 + `해치` 빗금, 문은 `F-DOOR`의 문짝 선 + 열림 호, 창은 `wid` 창틀 선, 가구는 `FUR` 선·블록 + `TEXT` 이름·치수 문자, 실 이름·천장고는 배치 공간 문자, 입면은 배치 공간 `입면선` + 회전 뷰포트, 도면틀은 `0.도면틀`.

| 파일 | 내용 | 확인하는 것 |
|---|---|---|
| `c01_box_room.dxf` | 4×3m 방, 열린 선 벽 150, 여닫이문 1, 창 1, 평면도 시트 1장 | 벽 재구성, 문·창 인식 |
| `c02_two_rooms.dxf` | 방 2개(이름은 배치 공간 문자), 가벽(`목공`), 가벽 숨은선 1, 문 2 | 실 분리, 좌표 변환, 숨은선 |
| `c03_l_shape.dxf` | L자 실 + 600×600 기둥 2 | 오목 다각형, 기둥 |
| `c04_with_elevation.dxf` | c01 + 입면 시트 1장(벽 4면, 회전 뷰포트 0/90/180/270°, 천장 2,350, 창대 400) | 입면 짝짓기 |
| `c05_ch_text.dxf` | c02 + 입면 없음 + `ch: 2440` | 천장고 문자 |
| `c06_doors.dxf` | 양개문 1, 미닫이(호 없음) 1 | 문 종류 |
| `c07_furniture.dxf` | 선으로 그린 책장 + 이름·치수 문자, 의자 블록 4, 문자 없는 상자 1, 4way 에어컨 1 | 가구·에어컨 |
| `c08_multi_plans.dxf` | 모형 공간에 평면 3벌, 평면도 뷰포트는 두 번째 | 최종 평면 선택 |
| `c09_no_sheet.dxf` | 배치 공간 없음 | 최종 평면 대체 규칙 |
| `c10_rotated.dxf` | c02 전체를 30도 회전·이동 | 축에 맞지 않은 도면 |
| `c11_errors.dxf` | 짝 없는 벽 선, 벽 밖의 문 호, 이름 없는 실, 뷰포트 없는 입면 | 경고 코드 |
| `c12_noise.dxf` | c02 + 치수·전기·설비·대응표 밖 레이어 다수 | 무시해야 할 것 무시 |
| `c13_builtins.dxf` | 주방: `FUR` 외곽 + 한 줄 대각선, X, 숨은선 외곽, `신발장` 문자, 기호 없는 외곽 / `Fur_B` 숨은선 침대 / 가전 `w595*h1927*d590` | 붙박이·이동 가구 구분, 문자 붙은 치수 |
| `c14_floor_pattern.dxf` | 실 3개: 300×600 줄눈 전체 / 일부 / 없음, 패턴도 시트에서만 `tile` 켬 | 바닥 무늬 메모 |
| `c15_wallpaper.dxf` | 도배마감 시트: 범례 3색, `82` 색 선 4개, `AREA-HAT` 색 채움 1개, 범례에 없는 색 선 1개 | 벽지 메모 |
| `c16_ceiling_lights.dxf` | `천장 h240`, `c-door` 외곽 + `+150` / 숫자 없는 외곽, 조명 블록 원형 124 ×4·사각 927 ×1, 기호표 L1~L2 | 우물천장, 조명 |
| `c17_names_from_elevation.dxf` | 평면도 시트에 실 이름 없음, 입면 시트 2장 제목 `거실`, `주방` | 입면 시트 제목으로 실 이름 |

### 샘플 프로젝트 (추후 제공)

실제 도면은 `testdata/samples/`에 둡니다 (Git 제외). 받은 것: 도면 1(사무실, 2.5MB, 평면·천장·입면 9장), 도면 2(주거, 46MB, 구조도·평면도·천장도·도배마감·패턴도·입면·조명 기호표). 추가 도면은 더 받지 않습니다.

원본 위치와 준비 방법 (Claude Code 작업 환경 포함):

| 도면 | 원본 위치 (프로젝트 공유 폴더) | `testdata/samples/`에 둘 이름 |
|---|---|---|
| 도면 1 (사무실) | `/mnt/project-files/uploads/hearth/6ac0cff5-3904-4f98-9a38-a48385e6399c` | `office01/drawings/office01.dwg` |
| 도면 2 (주거) | `/mnt/project-files/현대슈퍼빌0625.dwg` | `residence01/drawings/residence01.dwg` |

- 공유 폴더가 없는 환경에서는 사람에게 파일을 받아 같은 이름으로 둡니다
- DWG→DXF 변환기: Linux·WSL·클라우드 작업 환경은 `tools/setup_libredwg.sh`로 LibreDWG `dwg2dxf`(0.15)를 빌드합니다 (약 5분). 0.13.x가 만든 DXF는 `ezdxf.recover`가 읽지 못하는 것을 확인했습니다. Windows 사무실 PC는 ODA File Converter를 씁니다
- 실제 도면을 쓰는 테스트는 파일이나 변환기가 없으면 건너뜁니다 (CI에는 실제 도면이 없음)

받은 도면은:
1. 도면은 **고치지 않고** 그대로 해석해 안 읽히는 부분을 대응표·해석기 쪽에서 맞춤 (디자이너에게 도면 정리를 부탁하지 않음)
2. 해석 결과를 디자이너가 검토해 `testdata/samples/<project>/expected_scene.json`으로 확정 (골든 파일, Git 제외)
3. 이후 회귀 테스트에 사용 (`tests/unit/plan_parser/test_sample.py`, 파일이 없으면 건너뜀)

## 공통 통과 조건 (모든 모듈)

- `python -m pytest` 전체 통과, `ruff check .` 오류 0
- 새 코드는 Python 3.11에서 동작
- 사용자에게 보이는 문구는 한국어
- API 키·개인정보가 로그·테스트 자료에 없음
