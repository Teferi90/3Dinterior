# 모듈 ② 에셋 생성기 (asset_gen) 작업 지시서

## 1. 목적

메이커 제공 사진으로 (가) 가구·집기 3D 모델을 Tripo API로 만들고 실제 치수로 맞추며, (나) 바닥·벽·타일·필름 마감재를 반복 무늬 재질로 만든다. 결과는 ③ 에셋 라이브러리에 `draft`(검수 대기) 상태로 등록한다.

## 2. 범위 / 비범위

포함
- 사진 폴더 읽기, 배경 제거, Tripo 호출(단일 사진 / 다중 사진), 결과 GLB 내려받기
- 좌표축 정리(Z 위, 정면 -Y, 원점 = 바닥면 중심), 치수 맞춤, 경량 버전, 썸네일
- 재생성(최대 3회, 첫 생성 포함 4회), 비용 기록
- 마감재: 반복 무늬 만들기, 실제 크기, 광택 → 요철·거칠기 맵, 썸네일
- 페인트: 색상 코드만으로 등록

비범위
- Tripo 이외의 사진→3D 서비스 (Meshy 제외 확정, Hunyuan3D 금지). 오픈소스 대안(TRELLIS.2)은 예산 초과 시 사람 승인 후 별도 작업
- 정밀한 PBR 재질 스캔, 가구 내부 구조
- 승인 화면 (⑦에서 만듦. 이 모듈은 승인·재생성 함수를 제공)

## 3. 입력 / 출력

입력 폴더 (`<사진폴더>/<CODE>/`):
```
front.jpg  [left.jpg back.jpg right.jpg 45.jpg]   # 가구. 최소 front 1장
sample.jpg                                         # 마감재
info.toml
```
`info.toml` 예:
```toml
code = "SOFA-A01"
kind = "furniture"            # furniture | finish | paint
name_ko = "3인 패브릭 소파"
category = "sofa"
maker = "메이커명"
model_name = "모델명"
size_mm = [2200, 950, 820]    # 가로(정면 폭), 깊이, 높이
variants = [ { id = "beige", name_ko = "베이지", color_hex = "#D8CBB3", default = true },
             { id = "charcoal", name_ko = "차콜", color_hex = "#3C3C3E" } ]
# 마감재: tile_mm = [600, 600], gloss = "glossy"|"satin"|"matte", applies_to = ["floor"]
# 페인트: color_hex = "#F5F4F0", gloss = "matte"
```

출력: ③의 `library.add_draft(asset_json, files)` 호출로 `data/library/<kind>/<CODE>/`에 저장 (형식은 [`schemas/asset.schema.json`](../../schemas/asset.schema.json)).

명령:
- `interior3d asset gen <사진폴더> [--only CODE] [--dry-run]` (`--dry-run`은 API 호출 없이 예상 비용만 표시)
- `interior3d asset regen <CODE> --reason "다리 모양 다름"`
- `interior3d asset finish <사진폴더>` / `interior3d asset paint --code PT-WHITE-01 --hex "#F5F4F0" --name "화이트"`

## 4. 기능 요구사항

가구
- FR-1 사진 검사: 긴 변 1,000px 미만이면 `ASSET-001` 경고(진행은 함). 사진이 없거나 `info.toml` 필수 값이 없으면 `ASSET-002` 오류로 그 에셋만 건너뜀
- FR-2 배경 제거(rembg, CPU)를 하고 결과를 `source/nobg_*.png`로 보관
- FR-3 사진이 front + (left/back/right 중 1장 이상)이면 다중 사진 모드(`multiview_to_model`), 아니면 단일 사진 모드(`image_to_model`). `45.jpg`는 다중 모드에 쓰지 않고 검수 화면 비교용으로만 보관
- FR-4 Tripo 호출은 `asset_gen/tripo_client.py`의 `TripoClient` 하나로만. 기능: 이미지 업로드, 작업 생성, 상태 확인(폴링 간격 3초부터 최대 15초까지 늘림, 전체 10분 제한), 결과 다운로드. 요청 형식은 개발 시점의 공식 문서(developers.tripo3d.com)를 확인하고, 확인한 문서 URL과 날짜를 코드 주석에 남긴다
- FR-5 모델 버전·옵션(텍스처 포함, 고품질 형태 등)은 설정값. 기본값은 PoC 명세의 "재질 포함 + 고품질 형태"
- FR-6 호출 전 `cost_guard.reserve("tripo", 예상비용)`, 끝나면 실제 비용으로 `commit`. 실패한 작업은 과금 0으로 기록. 한도 초과면 호출하지 않고 `ASSET-010`
- FR-7 결과 GLB 정리: glTF(Y 위) → Z 위로 변환, 바닥면 중심을 원점으로, 정면이 -Y를 향하게. 정면 판단이 불확실하면 그대로 두고 검수 화면에서 90도 단위 회전 보정을 받을 수 있게 `rotate_asset(code, degrees)` 제공
- FR-8 치수 맞춤: 축마다 배율을 따로 계산해 `size_mm`에 정확히 맞춘다. 세 축 배율 중 최대/최소 비가 1.15를 넘으면 형태가 의심스럽다는 `ASSET-020` 경고를 `notes`에 남김
- FR-9 경량 버전: 면 수 20,000개 이하로 줄인 `model_lowpoly.glb`. 렌더용 `model.glb`는 300,000면 이하(넘으면 줄임)
- FR-10 썸네일 512×512 PNG (흰 배경, 45도 위에서 본 모습). Blender 없이 만들 수 있으면 우선(예: pyrender/trimesh 오프스크린), 어려우면 Blender 백그라운드 사용
- FR-11 재생성: 같은 사진으로 다시 호출, 시도 기록을 `generation.attempts`에 추가. 4번째 시도 후에는 더 못 하게 막고 `ASSET-030` ("수작업 보완 필요" 목록에 추가)
- FR-12 색상 변형은 형태 하나에 `variants`만 기록 (실제 색 바꾸기는 ④가 재질 색을 바꿔서 처리)

마감재
- FR-13 샘플 사진의 가운데 정사각형(짧은 변의 80%)을 잘라 이음새 없는 무늬로 만든다(가장자리 섞기 방식이면 충분). 1024×1024 basecolor
- FR-14 basecolor 밝기에서 normal 맵, 광택 선택값에서 roughness 맵 (glossy≈0.1, satin≈0.4, matte≈0.8 + 밝기에 따른 약간의 변화)
- FR-15 `tile_mm`를 `finish.tile_width/height`로 기록 (④가 이 크기로 무늬를 깐다)
- FR-16 마감재·페인트는 외부 API를 쓰지 않는다

## 5. 경고 코드

| 코드 | 수준 | 뜻 |
|---|---|---|
| ASSET-001 | warn | 사진 해상도 부족 |
| ASSET-002 | error | 사진·info.toml 누락 |
| ASSET-010 | error | 월 예산 한도 도달 |
| ASSET-011 | error | Tripo 호출 실패 (네트워크, 인증, 시간 초과) |
| ASSET-020 | warn | 치수 맞춤 배율 차이가 큼 (형태 의심) |
| ASSET-030 | warn | 재생성 한도 초과, 수작업 보완 필요 |
| ASSET-040 | warn | 마감재 사진이 너무 작거나 비스듬함 |

## 6. 외부 도구·라이브러리

- Tripo API (유료, 선불 충전). 키는 환경변수 `TRIPO_API_KEY`
- `rembg`(배경 제거, MIT), `Pillow`, `numpy`, `trimesh`, 면 수 줄이기(`fast-simplification` 또는 Blender Decimate)

## 7. 자동 테스트 통과 조건 (AT)

모두 `tests/unit/asset_gen/`, 실제 API 없이 `FakeTripoClient`(응답 `testdata/fixtures/tripo/*.json`, 결과 GLB는 테스트 안에서 trimesh로 만든 상자·원기둥)로 실행.

- AT-1 `info.toml` 읽기: 정상 예시 통과, 필수 값 누락 시 `ASSET-002`로 그 에셋만 건너뛰고 나머지는 진행
- AT-2 사진 구성별 모드 선택: front만 → `image_to_model`, front+left → `multiview_to_model`, 45만 추가 → `image_to_model`
- AT-3 Tripo 작업이 "진행 중 → 성공"으로 바뀌는 가짜 응답에서 결과를 받아 저장. "실패" 응답이면 `ASSET-011`과 과금 0 기록. 10분 제한 초과 시 시간 초과 처리 (시간은 가짜 시계로)
- AT-4 비용: 가짜 장부가 한도 직전이면 호출 자체를 하지 않음 (`FakeTripoClient` 호출 횟수 0)
- AT-5 좌표 정리: Y 위로 만든 1000×500×800 가짜 모델 → 결과 경계 상자 최소 Z = 0(±0.5mm), X·Y 중심 = 0(±0.5mm)
- AT-6 치수 맞춤: 결과 경계 상자가 `size_mm`과 ±1mm. 배율 차 1.2 입력이면 `ASSET-020`
- AT-7 경량 버전 면 수 ≤ 20,000, 렌더용 ≤ 300,000, 둘 다 열리는 GLB
- AT-8 재생성: 4번째 시도 후 다시 요청하면 거부되고 `ASSET-030`, `generation.attempts` 길이 4
- AT-9 결과 `asset.json`이 `asset.schema.json` 통과, 상태 `draft`
- AT-10 `--dry-run`은 API를 부르지 않고 예상 비용 합계를 출력
- AT-11 마감재: 결과 basecolor를 2×2로 이어 붙였을 때 이음새 열(좌우·상하 경계 각 2px)의 평균 밝기 차이가 이미지 전체 인접 픽셀 차이 평균의 2배 이하
- AT-12 마감재: normal 맵 픽셀이 단위 벡터로 해석 가능(길이 0.9~1.1), roughness 평균이 광택 선택과 맞음(glossy < satin < matte)
- AT-13 로그·`asset.json`에 API 키 문자열이 없음
- AT-14 (live, 사람 허락 후) 작은 실제 사진 1장으로 Tripo 생성 1회 → GLB 저장, 장부에 실제 비용 기록

## 8. 사람 확인 기준 (HC)

- HC-1 샘플 프로젝트 가구 10개 이상을 생성해, 디자이너가 원본 사진과 3D 썸네일을 나란히 보고 승인 비율을 기록 (목표 1회 승인 60% 이상)
- HC-2 형태가 부정확한 품목 유형(얇은 다리, 유리·금속 조명 등)을 `notes`에 기록해 목록으로 정리
- HC-3 마감재 5종 이상을 ④로 렌더해 무늬 크기와 이음새가 상담용으로 문제없는지 확인

## 9. 완료 정의

- AT-1~13 통과, AT-14 1회 실행 기록(PR에 비용과 소요 시간)
- HC-1~3 결과를 `docs/reports/asset-poc.md`에 정리 (샘플 프로젝트 도착 후)
