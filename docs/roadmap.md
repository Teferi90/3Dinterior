# 개발 로드맵 (1단계 PoC, 약 6주)

## 순서와 의존 관계

```
0. 기반 작업 (공통 부품, 스키마 모델, 비용 장부)
   │
   ├─▶ ① 도면 해석기 ──┐
   │                    ├─▶ ④ 장면 조립기 ──▶ ⑤ 클라우드 렌더 ──▶ ⑥ 비교 이미지
   ├─▶ ③ 에셋 라이브러리 ┘          ▲
   │        ▲                       │
   └─▶ ② 에셋 생성기 ───────────────┘
                                          ⑦ 운영 화면 (①~⑥을 화면으로 연결)
```

- ①과 ③은 서로 몰라도 됩니다. 둘 다 0단계 다음에 바로 시작할 수 있습니다
- ④는 ①의 출력(장면 명세)과 ③의 출력(라이브러리)이 필요하지만, `schemas/examples/`와 회색 상자 가구로 먼저 개발할 수 있습니다
- ⑥은 이미지 두 장과 리비전 파일만 있으면 되므로 언제든 따로 만들 수 있습니다
- ⑦은 마지막에 붙이되, 화면 뼈대는 일찍 만들어도 됩니다

## 주차별 계획

| 주차 | Claude Code 작업 | 사람이 할 일 | 끝났다는 증거 |
|---|---|---|---|
| 1 | 0단계 기반 작업, ① 착수(합성 도면 생성기 + 벽·실 추출) | 레이어 규칙 검토·확정, Tripo·RunPod 가입, 사무실 PC 사양 확인, 예산 승인 | `pytest` 통과, `c01~c03` 해석 결과 |
| 2 | ① 완료(입면도·붙박이·가구·경고), ④ 착수(벽·바닥·천장·문·창) | 표준 블록·템플릿으로 테스트 도면 1장 그려 보기 | 합성 도면 → Blender 빈 공간이 서는 미리보기 이미지 |
| 3 | ③ 완료, ② 완료(가구·마감재), ④ 붙박이·가구 배치 | 샘플 프로젝트 DWG·메이커 사진 제공, 메이커 사진 AI 업로드 허용 확인, 에셋 검수 | 샘플 프로젝트 에셋 30~50개 라이브러리 등록 |
| 4 | ④ 조명·카메라·재질 완료, ⑤ 완료 | **디자인 책임자 1차 리뷰** | 샘플 프로젝트 FHD 투시도 3~5장 |
| 5 | ⑥ 완료, ⑦ 완료, 1차 리뷰 의견 반영 | 운영 화면 시험 사용 | 상담 화면에서 바닥 교체 → 비교 이미지 |
| 6 | 버그 수정, 비용·시간 집계 보고서 | **디자인 책임자 최종 리뷰**, 비디자이너 5분 테스트 | 성공 기준 점검표 |

4주차 리뷰에서 품질이 크게 모자라면 5~6주차를 품질 개선(④의 조명·재질, ②의 재생성)에 먼저 씁니다.

## 0단계: 기반 작업 (별도 지시서 없이 이 절로 진행)

범위:
- `src/interior3d/common/`: `settings.py`, `scene_model.py`(pydantic 모델 + `load_scene`/`save_scene`/`validate_semantics`), `cost_guard.py`, `warnings.py`, `ids.py`
- `interior3d` 명령줄 뼈대 (하위 명령은 각 모듈에서 추가)
- GitHub Actions: 푸시마다 `pytest`와 `ruff` 실행 (Blender·live 제외)

통과 조건:
- AT-0.1 `schemas/examples/*.json`을 `load_scene` → `save_scene` 하면 의미상 같은 JSON (키 순서 무관)
- AT-0.2 `validate_semantics`가 `tests/unit/test_schema_examples.py`의 규칙을 모두 검사하고, 규칙마다 일부러 틀린 장면을 넣으면 해당 오류를 돌려줌
- AT-0.3 `cost_guard`: 가짜 장부로 월 합계 $99 → 통과, $101 → 경고 1회, $130 도달 → `BudgetExceeded`. 달이 바뀌면 합계 0부터
- AT-0.4 `settings`: `settings.toml`이 없으면 `settings.example.toml` 값으로 동작하고, 환경변수의 API 키를 읽되 키 값을 로그에 남기지 않음
- AT-0.5 CI에서 `pytest`·`ruff` 통과

## 모듈 지시서

| 모듈 | 지시서 | 크기 | 선행 |
|---|---|---|---|
| ① 도면 해석기 | [01-plan-parser.md](modules/01-plan-parser.md) | 큼 | 0 |
| ② 에셋 생성기 | [02-asset-generator.md](modules/02-asset-generator.md) | 중간 | 0, ③의 등록 함수 |
| ③ 에셋 라이브러리 | [03-asset-library.md](modules/03-asset-library.md) | 작음 | 0 |
| ④ 장면 조립기 | [04-scene-assembler.md](modules/04-scene-assembler.md) | 큼 | 0 (①③ 결과가 있으면 더 좋음) |
| ⑤ 클라우드 렌더 | [05-cloud-render.md](modules/05-cloud-render.md) | 중간 | ④ |
| ⑥ 비교 이미지 | [06-compare-image.md](modules/06-compare-image.md) | 작음 | 0 |
| ⑦ 운영 화면 | [07-web-console.md](modules/07-web-console.md) | 중간~큼 | ①~⑥ |

## Claude Code에게 일을 맡기는 방법

모듈 하나를 시작할 때 Claude Code에 이렇게 요청하면 됩니다:

> `docs/modules/03-asset-library.md` 지시서대로 에셋 라이브러리 모듈을 만들어 줘. 시작 전에 CLAUDE.md와 지시서를 읽고, 모든 AT를 통과시킨 뒤 PR을 올려 줘. 지시서와 다르게 해야 하는 부분이 있으면 먼저 물어봐.

한 번에 모듈 하나씩, PR 하나씩 진행하고, PR마다 HC(사람 확인 기준)를 직접 확인한 뒤 합칩니다. 큰 모듈(①, ④)은 지시서의 "작업 순서"대로 PR을 2~3개로 나눠도 됩니다.

## 1주차 전에 정해야 할 것 (미정)

| 항목 | 영향 받는 모듈 |
|---|---|
| 레이어 규칙 확정 (☆ 추가 레이어 포함) | ① |
| 사무실 PC 사양 (Windows 버전, GPU, VRAM) | ④ 미리보기, ⑦ |
| Tripo·RunPod 계정과 결제 수단, 월 예산 승인 | ②, ⑤ |
| 메이커 사진을 외부 AI에 올려도 되는지 | ② 실제 실행 |
| 샘플 프로젝트 (3주차 전) | ②~⑦ 실데이터 검증 |
| 최종 해상도 (일단 FHD) | ⑤ |
