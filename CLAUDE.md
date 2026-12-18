# CLAUDE.md — 이 저장소에서 일하는 Claude Code를 위한 규칙

## 프로젝트 한 줄 요약

인테리어 디자이너의 DWG 도면(평면도+입면도)과 메이커 사진으로 Blender 3D 장면을 자동으로 만들고, 클라우드 GPU에서 투시도를 렌더하며, 상담 중 마감재·가구·색상을 바꿔 수정 전·후 비교 이미지를 뽑는 시스템. 현재 1단계(PoC).

## 작업을 시작하기 전에 반드시 읽을 것

1. 맡은 모듈의 작업 지시서: `docs/modules/0N-*.md`
2. 모듈 간 약속: `docs/scene-spec.md`, `schemas/scene.schema.json`, `schemas/asset.schema.json`, `schemas/project.schema.json`
3. 전체 구조: `docs/architecture.md`
4. 테스트 규칙: `docs/testing.md`

작업 지시서의 "자동 테스트 통과 조건(AT-*)"을 모두 통과해야 그 모듈이 완료입니다. 조건이 애매하거나 서로 모순되면 추측하지 말고 작업을 멈추고 사람에게 질문을 남깁니다.

## 언어와 버전

- Python 3.11 이상으로 작성 (3.12 이상 전용 문법 금지). Blender 5.2 LTS 내장 Python은 3.13이므로, `bpy` 코드는 3.13에서도 돌아야 한다
- Blender 5.2 LTS. `bpy`를 import 하는 코드는 `src/interior3d/scene_builder/blender/` 안에만 둔다
- 주요 라이브러리: ezdxf, jsonschema, pydantic v2, Pillow, rembg, trimesh, openpyxl, httpx, FastAPI, pytest
- 문서, 화면 문구, 경고 메시지(사용자에게 보이는 것)는 한국어. 코드 식별자와 커밋 메시지는 영어

## 폴더 구조

```
src/interior3d/
  common/          # 공통: 설정 로드, 로깅, 장면 명세 모델(pydantic), 비용 장부(cost guard)
  plan_parser/     # ① 도면 해석기
  asset_gen/       # ② 에셋 생성기 (tripo_client.py, finish_material.py 등)
  library/         # ③ 에셋 라이브러리
  scene_builder/   # ④ 장면 조립기 (blender/ 하위만 bpy 사용)
  render_cloud/    # ⑤ 클라우드 렌더 연동
  compare/         # ⑥ 비교 이미지 합성
  webapp/          # ⑦ 운영 화면 (FastAPI + 템플릿)
  project/         # ⑧ 프로젝트 관리자 (장부, 단계 실행, 변경 적용, 자연어 수정)
  cli.py           # `interior3d` 명령줄 진입점
schemas/           # JSON 스키마와 예시 (모듈 간 계약. 바꾸려면 아래 "계약 변경" 절차)
tests/
  unit/<module>/   # 빠른 테스트 (외부 서비스·Blender 없이)
  blender/         # Blender 안에서 도는 테스트
  live/            # 실제 Tripo·RunPod 호출 (돈이 듦, 기본 실행 안 함)
  e2e/             # 운영 화면 브라우저 테스트 (Playwright)
testdata/          # 테스트 자료 (testdata/README.md 참고)
tools/             # 개발 보조 스크립트 (테스트 DXF 생성기 등)
config/            # settings.example.toml (실제 settings.toml은 커밋 금지)
data/              # 실행 중 생기는 파일 (Git 제외)
```

## 명령

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

python -m pytest                                  # 기본: unit 테스트만 (빠름, 무료)
python -m pytest tests/unit/plan_parser           # 모듈 하나만
blender --background --factory-startup --python-exit-code 1 --python tests/blender/run_tests.py   # Blender 테스트
python -m pytest -m live                          # 실제 API 호출 (사람이 허락했을 때만)
ruff check . && ruff format --check .             # 린트
```

`BLENDER_BIN` 환경변수가 있으면 `blender` 대신 그 경로를 쓴다.

## 코딩 규칙

- 단위: 장면 명세와 모든 모듈 내부 계산은 mm. Blender로 넘길 때만 m로 바꾼다 (`mm / 1000`). 변환은 `scene_builder` 한 곳에서만
- 좌표계: 평면도 DXF의 원점과 축을 그대로 쓴다. X=도면 오른쪽, Y=도면 위쪽, Z=바닥에서 위로. 회전은 도(degree), Z축 기준 반시계 방향
- 모든 객체는 장면 명세의 `id`를 Blender 객체 이름으로 그대로 쓴다 (테스트와 화면이 이 이름으로 찾는다)
- 외부 서비스 호출(Tripo, RunPod, Claude API)은 반드시 각 모듈의 클라이언트 클래스 하나를 거치고, 테스트에서는 가짜(fake) 클라이언트로 바꿀 수 있게 만든다
- 돈이 드는 호출은 전부 `common.cost_guard`를 거친다. 월 누적 $100 넘으면 경고, $130 이상이면 새 호출을 막는다 (설정값)
- 사용자에게 보이는 경고는 `{code, level, message_ko, ref}` 형식. 코드 목록은 각 모듈 지시서에 있다
- 함수에 타입 힌트를 단다. 공개 함수에는 한 줄 이상 docstring
- 설정값(해상도, 기본 천장고, 예산 한도 등)은 코드에 박지 말고 `config/settings.toml`에서 읽는다

## 계약 변경 절차

`schemas/` 아래 파일이나 `docs/scene-spec.md`를 바꿔야 하면:
1. 지금 작업과 별도 커밋으로 스키마와 문서를 함께 바꾼다
2. `schema_version`의 MINOR(하위 호환) 또는 MAJOR(호환 깨짐)를 올린다
3. `schemas/examples/`의 예시가 새 스키마를 통과하게 고친다 (`tests/unit/test_schema_examples.py`)
4. PR 설명에 "계약 변경"이라고 적고 영향을 받는 모듈을 나열한다

## 하지 말 것

- Hunyuan3D 모델·API 사용 금지 (한국이 라이선스 대상에서 제외됨)
- Meshy 등 Tripo 이외의 사진→3D 서비스 추가 금지 (대안 검토는 사람 승인 후)
- API 키, 비밀번호를 코드·테스트·로그·커밋에 넣지 말 것. `.env` 또는 `config/settings.toml`(둘 다 Git 제외)에서 읽는다
- 큰 파일(.blend, .glb, .dwg, 렌더 이미지, 메이커 사진)을 Git에 커밋하지 말 것. 테스트 자료 크기 제한은 `docs/testing.md`
- `pytest -m live` 테스트를 사람 허락 없이 실행하지 말 것 (돈이 듦)
- 테스트를 통과시키려고 테스트를 지우거나 건너뛰게(skip) 바꾸지 말 것
- 도면에 없는 벽·문·창을 추측해서 만들지 말 것. 모르면 경고를 남긴다
- 디자이너에게 3D용 새 레이어·블록·작도 방식을 요구하는 해결책을 만들지 말 것. 회사 도면을 그대로 읽도록 해석기와 레이어 대응표(`config/layer-map.example.toml`)를 고친다 ([docs/layer-rules.md](docs/layer-rules.md))
- 디자이너에게 설정 파일(TOML, JSON)을 직접 편집하게 만들지 말 것. 사람이 넣는 정보는 운영 화면이나 엑셀 양식으로 받는다
- 상담용 화면·자연어 수정에서 벽·문·창·치수를 바꿀 수 있게 만들지 말 것 (디자이너만 도면에서 수정)
- 장면 명세 새 버전과 `project.json`은 ⑧ 프로젝트 관리자 함수로만 만들고 고칠 것 (다른 모듈이 직접 쓰지 않음)

## 완료 보고 형식

모듈 작업을 마치면 PR 설명에 아래를 적는다:
- 통과한 AT 번호 목록과 실행한 명령
- 사람 확인 기준(HC-*)을 확인할 수 있는 방법 (명령, 열어 볼 파일)
- 지시서와 다르게 한 점과 그 이유
- 남은 문제
