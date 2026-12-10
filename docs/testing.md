# 테스트 규칙과 테스트 자료

## 테스트 4단계

| 단계 | 폴더 | 실행 | 비용·시간 | 언제 |
|---|---|---|---|---|
| 단위(unit) | `tests/unit/<module>/` | `python -m pytest` | 무료, 1분 이내 | 매 변경 |
| Blender | `tests/blender/` | `blender --background --factory-startup --python-exit-code 1 --python tests/blender/run_tests.py` | 무료, 수 분 | ④ 장면 조립기, ⑤의 렌더 스크립트 |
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

모듈 1 작업에서 아래 케이스를 코드로 생성하는 스크립트를 먼저 만듭니다. 샘플 프로젝트 없이도 도면 해석기를 개발·검증할 수 있게 하기 위함입니다.

| 파일 | 내용 | 확인하는 것 |
|---|---|---|
| `c01_box_room.dxf` | 4×3m 방, 벽 150, 문 1, 창 1 | 기본 추출 |
| `c02_two_rooms.dxf` | 방 2개, 가벽, 문 2 | 실 분리, 가벽 |
| `c03_l_shape.dxf` | L자 실 | 오목 다각형 |
| `c04_with_elevation.dxf` | c01 + 입면도 2개 (천장고 2,350, 창대 400) | 입면도 짝짓기 |
| `c05_ceiling_step.dxf` | 우물천장 1 (2,500) | `3D-CEIL` |
| `c06_kitchen.dxf` | 하부장·상부장·키큰장 + 마감 문자 | 붙박이, 마감재 |
| `c07_furniture.dxf` | 가구 블록 5개, 회전 0/90/180/-45, 라이브러리에 없는 코드 1개 | 가구 배치, 경고 |
| `c08_errors.dxf` | 닫히지 않은 벽, 벽 밖의 창, 짝 없는 입면 번호, 실 이름 없는 실 | 경고 코드 |
| `c09_noise.dxf` | c02 + 치수·해치·주석·규칙 외 레이어 다수 | 무시해야 할 것 무시 |
| `c10_rotated.dxf` | c02 전체를 30도 회전·이동 | 축에 맞지 않은 도면 |

### 샘플 프로젝트 (추후 제공)

실제 샘플 프로젝트(DWG 1건 + 메이커 사진 + 기존 투시도)는 3주차 전에 받아 `testdata/samples/`에 둡니다. 받은 뒤:
1. 도면이 레이어 규칙을 지키도록 디자이너가 정리
2. 해석 결과를 디자이너가 검토해 `testdata/samples/<project>/expected_scene.json`으로 확정 (골든 파일, Git 제외)
3. 이후 회귀 테스트에 사용 (`tests/unit/plan_parser/test_sample.py`, 파일이 없으면 건너뜀)

## 공통 통과 조건 (모든 모듈)

- `python -m pytest` 전체 통과, `ruff check .` 오류 0
- 새 코드는 Python 3.11에서 동작
- 사용자에게 보이는 문구는 한국어
- API 키·개인정보가 로그·테스트 자료에 없음
