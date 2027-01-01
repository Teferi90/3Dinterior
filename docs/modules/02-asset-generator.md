# 모듈 ② 에셋 생성기 (asset_gen) 작업 지시서

## 1. 목적

메이커 제공 사진으로 (가) 가구·집기 3D 모델을 Tripo API로 만들고 실제 치수로 맞추며, (나) 바닥·벽·타일·필름 마감재를 반복 무늬 재질로 만든다. 결과는 ③ 에셋 라이브러리에 `draft`(검수 대기) 상태로 등록한다.

## 2. 범위 / 비범위

포함
- 등록 접수(intake): 화면 입력·엑셀 일괄 등록·AI 자동 채우기로 들어온 정보를 검사해 내부 접수 파일로 만들기 (디자이너가 설정 파일을 직접 쓰지 않음)
- 배경 제거, Tripo 호출(단일 사진 / 다중 사진), 결과 GLB 내려받기
- 좌표축 정리(Z 위, 정면 -Y, 원점 = 바닥면 중심), 치수 맞춤, 경량 버전, 썸네일
- 재생성(최대 3회, 첫 생성 포함 4회), 비용 기록
- 마감재: 반복 무늬 만들기, 실제 크기, 광택 → 요철·거칠기 맵, 썸네일
- 페인트: 색상 코드만으로 등록

비범위
- Tripo 이외의 사진→3D 서비스 (Meshy 제외 확정, Hunyuan3D 금지). 오픈소스 대안(TRELLIS.2)은 예산 초과 시 사람 승인 후 별도 작업
- 정밀한 PBR 재질 스캔, 가구 내부 구조
- 입력·승인 화면 (⑦에서 만듦. 이 모듈은 접수·검사·자동 채우기·승인·재생성 함수를 제공)

## 3. 입력 / 출력

디자이너는 정보 파일을 직접 쓰지 않는다. ⑦ 화면 입력, 엑셀 일괄 등록, AI 자동 채우기 중 무엇으로 들어오든 이 모듈의 `intake` 함수가 **내부 접수 파일**(`intake.json`)을 만들고, 이후 생성 단계는 이 파일만 읽는다. 사용자 절차는 [사용자 작업 가이드 1장](../user-guide.md) 참고.

접수 폴더 (`data/intake/<intake_id>/`, 시스템이 만듦):
```
photos/<원래 파일 이름>        # 올린 사진 그대로
intake.json                    # 아래 형식
```

`intake.json` 예 (가구):
```json
{
  "intake_id": "20261215-0007",
  "kind": "furniture",
  "category": "sofa",
  "name_ko": "3인 패브릭 소파",
  "size_mm": [2200, 950, 820],
  "photos": [ { "file": "photos/IMG_0412.jpg", "view": "front" },
              { "file": "photos/IMG_0413.jpg", "view": "left" } ],
  "maker": "메이커명", "model_name": "모델명",
  "variants": [ { "name_ko": "베이지", "color_hex": "#D8CBB3", "default": true },
                { "name_ko": "차콜", "color_hex": "#3C3C3E" } ],
  "code": null,
  "source": "form",
  "ai_filled": { "fields": ["maker", "model_name", "size_mm"], "confirmed": true, "from": "https://..." }
}
```
- `source`: `form`(화면) | `excel`(엑셀) | `folder`(사진만 넣은 폴더에서 화면으로 마저 입력)
- 마감재: `category`(floor|wall|tile|film|ceiling), `name_ko`, `tile_mm`, `gloss`(없으면 satin), `photos`(view = `sample`)
- 페인트: `name_ko`, `color_hex`, `gloss`(없으면 matte), 사진 없음
- `code`가 null이면 등록할 때 ③ `Library.next_code(kind, category)`로 자동 부여

필수 항목 (이것만 있으면 접수됨):

| 종류 | 필수 | 선택 (기본값) |
|---|---|---|
| furniture | 정면 사진 1장, category, name_ko, size_mm 3개 | 나머지 사진, maker, model_name, variants (없으면 기본 변형 1개) |
| finish | sample 사진 1장, category, name_ko, tile_mm 2개 | gloss(satin), applies_to(category로 추정), maker, model_name |
| paint | name_ko, color_hex | gloss(matte), maker_color_code |

출력: ③의 `library.add_draft(asset_json, files)` 호출로 `data/library/<kind>/<CODE>/`에 저장 (형식은 [`schemas/asset.schema.json`](../../schemas/asset.schema.json)).

명령:
- `interior3d asset intake-excel <엑셀파일> --photos <사진폴더>` (검사 결과 표 출력, `--commit`이면 접수)
- `interior3d asset gen [--intake ID ...|--all-pending] [--dry-run]` (`--dry-run`은 API 호출 없이 예상 비용만 표시)
- `interior3d asset regen <CODE> --reason "다리 모양 다름"`
- `interior3d asset finish <사진폴더>` / `interior3d asset paint --code PT-WHITE-01 --hex "#F5F4F0" --name "화이트"`

## 4. 기능 요구사항

등록 접수 (`asset_gen/intake.py`, `asset_gen/spec_extract.py`)
- FR-A1 `validate_intake(dict) -> list[Problem]`: 위 필수 항목 표대로 검사. 문제마다 어느 칸인지(`field`)와 한국어 문구를 돌려줘 ⑦이 그 칸을 빨갛게 표시할 수 있게 함. 치수는 50~10,000mm 범위 밖이면 "치수를 확인해 주세요" 경고
- FR-A2 사진 방향: 화면에서 고른 값이 우선. 폴더·엑셀로 들어온 사진은 파일 이름에 방향 단어가 있으면 자동 지정(`front|정면`, `left|좌측|왼쪽`, `back|뒷면|후면`, `right|우측|오른쪽`, `45|45도`, 대소문자 무시). 단어가 없으면 사진이 1장일 때만 `front`로, 여러 장이면 `view: null`로 두고 ⑦이 묻게 함
- FR-A3 엑셀 일괄 등록: `asset_gen/templates/에셋_일괄등록.xlsx` 양식 생성 함수(분류·종류·광택 칸은 데이터 유효성 목록), 읽기 함수(`openpyxl`). 칸 이름은 한국어(사진폴더, 종류, 분류, 이름, 가로, 깊이, 높이, 무늬가로, 무늬세로, 광택, 메이커, 모델명, 색상). 분류·광택은 한국어 값(소파, 반광…)을 내부 값으로 바꿈. 줄마다 결과(정상/문제 목록)를 돌려주고, 정상인 줄만 접수
- FR-A4 엑셀 "색상" 칸은 쉼표로 구분한 색 이름. 색상 코드가 없으면 `color_hex: null`로 두고 ⑦에서 고르게 함 (null 변형이 있으면 3D 생성은 진행하되 승인 전에 채워야 함)
- FR-A5 AI 자동 채우기(선택 기능, 설정 `spec_extract.enabled`): 입력 = 제품 페이지 URL, 사양 이미지, PDF 페이지. Claude API(비전)에 "이름, 메이커, 모델명, 가로·깊이·높이(mm), 색상 이름 목록"을 정해진 JSON으로 달라고 요청. 클라이언트는 `SpecExtractClient` 하나로만, 모델은 설정값, 키는 환경변수 `ANTHROPIC_API_KEY`, 비용은 `cost_guard`
- FR-A6 AI가 못 읽은 칸은 null로 둔다(추측 금지 지시 포함). 단위가 cm·m·inch면 mm로 바꾸고 원문 값을 함께 돌려줌. 결과의 모든 칸은 `ai_filled.fields`에 기록되고, 사람이 확인(`confirmed: true`)하기 전에는 접수 완료가 안 됨
- FR-A7 URL 읽기가 막히면(접속 거부, 로그인 필요) "페이지를 읽지 못했습니다. 사양표 화면을 캡처해서 넣어 주세요." 안내
- FR-A8 `info.toml`은 사용하지 않는다. (개발·테스트 편의로 `intake.json`을 직접 만드는 것은 허용)

가구
- FR-1 사진 검사: 긴 변 1,000px 미만이면 `ASSET-001` 경고(진행은 함). 접수 검사(FR-A1)를 통과하지 못한 접수는 생성하지 않음 (`ASSET-002`)
- FR-2 보낼 사진 준비: 기본은 배경을 지우지 않고 사진을 그대로 보낸다(45도 사진 1장을 그대로 넣은 Tripo 플랫폼 결과가 더 좋았음, 2027-01-01). 설정 `background = "auto"`면 단색이 아닌 배경만 rembg(CPU)로 지우고, 지운 결과가 제품 치수의 가로세로 비율과 맞지 않으면 원본을 쓰고 `ASSET-005`. 보낸 사진은 `source/nobg_*.png`로 보관
- FR-3 사진 방향은 `intake.json`의 `view`를 따른다. front + (left/back/right 중 1장 이상)이면 다중 사진 모드(`multiview_to_model`), 아니면 단일 사진 모드(`image_to_model`). 단일 모드에서는 `45` 사진이 있으면 그 1장을, 없으면 front를 보낸다(같은 소파에서 정면 1장은 등받이 칸 수가 틀렸고 45도 1장은 맞았음, 2027-01-01). `45` 사진은 다중 모드에 쓰지 않는다(Tripo가 정면·왼쪽·뒷면·오른쪽만 받음). 다시 만들 때 `--use front|45`로 1장을 직접 고를 수 있다
- FR-4 Tripo 호출은 `asset_gen/tripo_client.py`의 `TripoClient` 하나로만. 기능: 이미지 업로드, 작업 생성, 상태 확인(폴링 간격 3초부터 최대 15초까지 늘림, 전체 10분 제한), 결과 다운로드. 요청 형식은 개발 시점의 공식 문서(글로벌 사이트 developers.tripo3d.ai)를 확인하고, 확인한 문서 URL과 날짜를 코드 주석에 남긴다
- FR-5 모델 버전·옵션(텍스처 포함, 고품질 형태 등)은 설정값. 기본값은 PoC 명세의 "재질 포함 + 고품질 형태"
- FR-6 호출 전 `cost_guard.reserve("tripo", 예상비용)`, 끝나면 실제 비용으로 `commit`. 실패한 작업은 과금 0으로 기록. 한도 초과면 호출하지 않고 `ASSET-010`
- FR-7 결과 GLB 정리: glTF(Y 위) → Z 위로 변환, 바닥면 중심을 원점으로, 정면이 -Y를 향하게. 정면 판단이 불확실하면 그대로 두고 검수 화면에서 90도 단위 회전 보정을 받을 수 있게 `rotate_asset(code, degrees)` 제공. 만들거나 돌린 뒤 `front_check(code)`가 제품 사진과 네 방향 그림을 나란히 놓은 `data/photo-check/<코드>/front.html`을 만든다 (비용 없음)
- FR-8 치수 맞춤: 축마다 배율을 따로 계산해 `size_mm`에 정확히 맞춘다. 세 축 배율 중 최대/최소 비가 1.15를 넘으면 형태가 의심스럽다는 `ASSET-020` 경고를 `notes`에 남김
- FR-9 경량 버전: 면 수 20,000개 이하로 줄인 `model_lowpoly.glb`. 렌더용 `model.glb`는 300,000면 이하(넘으면 줄임)
- FR-10 썸네일 512×512 PNG (흰 배경, 45도 위에서 본 모습). Blender 없이 만들 수 있으면 우선(예: pyrender/trimesh 오프스크린), 어려우면 Blender 백그라운드 사용
- FR-11 재생성: 같은 사진으로 다시 호출, 시도 기록을 `generation.attempts`에 추가. 4번째 시도 후에는 더 못 하게 막고 `ASSET-030` ("수작업 보완 필요" 목록에 추가)
- FR-12 색상 변형은 형태 하나에 `variants`만 기록 (실제 색 바꾸기는 ④가 재질 색을 바꿔서 처리). 변형 id는 색 이름에서 자동으로 만듦(영문 소문자 음역 또는 `v1`, `v2`…)
- FR-12b 치수 고치기 `resize_asset(code, size_mm)`: 다시 생성하지 않고 FR-8 치수 맞춤만 다시 실행 (비용 없음). 마감재는 `tile_mm`만 바꿈

마감재
- FR-13 샘플 사진의 가운데 정사각형(짧은 변의 80%)을 잘라 이음새 없는 무늬로 만든다(가장자리 섞기 방식이면 충분). 1024×1024 basecolor
- FR-14 basecolor 밝기에서 normal 맵, 광택 선택값에서 roughness 맵 (glossy≈0.1, satin≈0.4, matte≈0.8 + 밝기에 따른 약간의 변화)
- FR-15 접수의 `tile_mm`를 `finish.tile_width/height`로 기록 (④가 이 크기로 무늬를 깐다)
- FR-16 마감재·페인트는 외부 API를 쓰지 않는다

## 5. 경고 코드

| 코드 | 수준 | 뜻 |
|---|---|---|
| ASSET-001 | warn | 사진 해상도 부족 |
| ASSET-002 | error | 접수 필수 항목 누락 (사진, 분류, 이름, 치수) |
| ASSET-003 | warn | 사진 방향을 알 수 없음 (화면에서 지정 필요) |
| ASSET-004 | warn | AI 자동 채우기 실패 또는 일부 칸 못 읽음 |
| ASSET-005 | warn | 배경 제거 결과를 믿을 수 없어 원본 사진을 보냄 |
| ASSET-010 | error | 월 예산 한도 도달 |
| ASSET-011 | error | Tripo 호출 실패 (네트워크, 인증, 시간 초과) |
| ASSET-020 | warn | 치수 맞춤 배율 차이가 큼 (형태 의심) |
| ASSET-030 | warn | 재생성 한도 초과, 수작업 보완 필요 |
| ASSET-040 | warn | 마감재 사진이 너무 작거나 비스듬함 |

## 6. 외부 도구·라이브러리

- Tripo API (유료, 선불 충전). 키는 환경변수 `TRIPO_API_KEY`
- Claude API (AI 자동 채우기, 선택 기능, 사용량 과금). 키는 환경변수 `ANTHROPIC_API_KEY`
- `openpyxl`(엑셀), `rembg`(배경 제거, MIT), `Pillow`, `numpy`, `trimesh`, 면 수 줄이기(`fast-simplification` 또는 Blender Decimate)

## 7. 자동 테스트 통과 조건 (AT)

모두 `tests/unit/asset_gen/`, 실제 API 없이 `FakeTripoClient`(응답 `testdata/fixtures/tripo/*.json`, 결과 GLB는 테스트 안에서 trimesh로 만든 상자·원기둥)로 실행.

- AT-A1 `validate_intake`: 가구·마감재·페인트 정상 예시 통과. 필수 칸을 하나씩 빼면 그 칸 이름(`field`)이 담긴 문제 1건
- AT-A2 사진 방향: `정면.jpg`→front, `IMG_LEFT_02.png`→left, `소파 45도.jpeg`→45, 방향 단어 없는 사진 1장→front, 2장→둘 다 null + `ASSET-003`
- AT-A3 엑셀: 양식 생성 → 정상 3줄 + 문제 2줄(사진 폴더 없음, 높이 빈칸) 입력 → 정상 3줄만 접수, 문제 줄은 줄 번호와 칸 이름이 담긴 한국어 메시지. 한국어 분류·광택 값이 내부 값으로 바뀜
- AT-A4 AI 자동 채우기: `FakeSpecExtractClient`(응답 `testdata/fixtures/spec_extract/*.json`)로 cm 단위 응답 → mm로 변환, 못 읽은 칸은 null, `confirmed` 전에는 접수 거부
- AT-A5 AI 자동 채우기를 설정에서 끄면 함수가 "사용 안 함" 오류를 돌려주고 외부 호출 0회
- AT-1 접수 검사를 통과하지 못한 접수는 `ASSET-002`로 건너뛰고 나머지는 진행
- AT-2 사진 구성별 모드 선택: front만 → `image_to_model`, front+left → `multiview_to_model`, front+45 → `image_to_model`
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
- AT-13 로그·`asset.json`·`intake.json`에 API 키 문자열이 없음
- AT-13b `resize_asset`: 외부 호출 0회, 결과 경계 상자가 새 치수 ±1mm
- AT-14 (live, 사람 허락 후) 작은 실제 사진 1장으로 Tripo 생성 1회 → GLB 저장, 장부에 실제 비용 기록

## 8. 사람 확인 기준 (HC)

- HC-1 샘플 프로젝트 가구 10개 이상을 생성해, 디자이너가 원본 사진과 3D 썸네일을 나란히 보고 승인 비율을 기록 (목표 1회 승인 60% 이상)
- HC-2 형태가 부정확한 품목 유형(얇은 다리, 유리·금속 조명 등)을 `notes`에 기록해 목록으로 정리
- HC-4 디자이너가 화면 입력(방법 A)으로 가구 1건을 3분 안에 접수, 엑셀로 10건을 한 번에 접수해 봄
- HC-5 메이커 제품 페이지 5곳으로 AI 자동 채우기를 해 보고, 치수를 맞게 읽은 비율을 기록
- HC-3 마감재 5종 이상을 ④로 렌더해 무늬 크기와 이음새가 상담용으로 문제없는지 확인

## 9. 완료 정의

- AT-1~13 통과, AT-14 1회 실행 기록(PR에 비용과 소요 시간)
- HC-1~3 결과를 `docs/reports/asset-poc.md`에 정리 (샘플 프로젝트 도착 후)

## 사용법

```bash
interior3d asset excel-template 목록.xlsx                          # 엑셀 일괄 등록 양식 만들기
interior3d asset intake-excel 목록.xlsx --photos 사진폴더           # 검사만. --commit을 붙이면 정상인 줄을 접수
interior3d asset finish 샘플.jpg --category tile --name "포세린 타일" --tile 600x600 --gloss matte   # 무료
interior3d asset paint --name "웜 화이트" --hex "#F2EFE9"                                          # 무료
interior3d asset tripo-key               # Tripo 키를 이 PC에 저장하고 잔액 확인 (무료)
interior3d asset tripo-check             # 키와 잔액 확인 (무료)
interior3d asset gen --all-pending --dry-run   # 호출 없이 예상 비용만
interior3d asset gen --all-pending       # 접수한 가구 만들기 (Tripo 비용이 듦)
interior3d asset regen SOFA-A01 --reason "등받이가 다름"   # 다시 만들기 (비용이 듦)
interior3d asset regen SOFA-A01 --reason "..." --use 45 --dry-run   # 보낼 사진만 확인 (무료)
interior3d asset rebuild SOFA-A01        # 받아 둔 3D 원본으로 모델·썸네일 다시 만들기 (무료)
interior3d asset front SOFA-A01          # 3D 정면이 맞는지 사진과 비교하는 화면 (무료)
interior3d asset rotate | resize | color # 정면, 치수, 색 고치기 (무료)
```

세부 옵션은 각 명령에 `--help`를 붙이면 나온다.

### 3주차 구현 범위

- `src/interior3d/asset_gen/`: 접수 검사, 엑셀 양식·일괄 접수, AI 자동 채우기(기본 꺼짐), 배경 제거, Tripo v3 클라이언트, 치수 맞춤, 경량 모델, 썸네일, 마감재 이미지
- 통과: AT-A1~A5, AT-1~13, AT-13b (`tests/unit/asset_gen`, 가짜 Tripo와 가짜 Claude). **AT-14(실제 생성)는 실행하지 않음**: Tripo 계정과 사람 허락이 필요
- Tripo는 글로벌 사이트(developers.tripo3d.ai)를 쓴다. 중국 사이트(.com)와는 계정·키·잔액이 분리되어 있다. 규격은 2026-12-31 공식 문서 기준: 가구 1건 55크레딧(약 $0.55: H3.5 + 보통 재질 + 정밀 형태). `--texture detailed`(HD)는 +$0.10, `extreme`(8K)은 +$0.20, 실패한 작업은 과금 없음, 결과 주소는 7일 동안 유효
- 결과 모델의 정면 방향: 공식 문서에 좌표계 설명이 없어 설정 `[tripo] front_axis`로 두었다. 첫 실제 생성(정면 사진 1장)의 썸네일에서 `+x`가 맞는 것을 확인했다. 45도 사진 1장으로 만든 결과는 `interior3d asset front 코드`로 확인한다
- 2027-01-01 첫 실제 생성(밝은 3인 소파)에서 고친 것: Tripo 모델은 무늬 조각마다 꼭짓점이 따로라 면을 줄이면 조각 경계가 벌어졌다. 같은 자리 꼭짓점을 합쳐 줄이고 무늬 좌표를 다시 입힌다. 배경 제거가 쿠션만 남긴 문제는 FR-2처럼 막는다
- 결과가 시간 초과이거나 치수 맞춤에 실패한 시도는 과금됐을 수 있어 예상 비용을 장부에 적는다
- 색상 변형: 기본 색은 사진 색 그대로 쓰고, 나머지 색만 재질 색을 바꾼다
- 마감재는 사진 가운데 80%를 쓰고 가장자리를 섞으므로, 타일 줄눈이 필요하면 줄눈이 사진 안쪽에 있어야 한다. 줄눈이 테두리에만 있는 사진은 줄눈이 사라진다
- `ASSET-040`은 작은 사진만 찾는다. 비스듬히 찍은 사진은 아직 찾지 못한다
