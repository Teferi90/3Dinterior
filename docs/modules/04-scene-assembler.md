# 모듈 ④ 장면 조립기 (scene_builder) 작업 지시서

## 1. 목적

장면 명세(`scene.json`)와 에셋 라이브러리로 Blender 5.2 LTS 장면을 자동으로 만든다: 벽·바닥·천장·문·창, 붙박이장·주방(치수 기반 자동 생성), 가구 배치, 마감재, 조명 프리셋, 카메라. 결과는 디자이너가 열어 볼 수 있는 `.blend`와 클라우드 렌더용 묶음(bundle)이다.

## 2. 범위 / 비범위

포함
- 두 층 구조:
  - **계획 층** (`scene_builder/plan.py`, bpy 없음): 장면 명세 → "만들 것 목록"(메시 꼭짓점·면, 재질 지정, 배치 행렬). 일반 pytest로 시험
  - **실행 층** (`scene_builder/blender/`, bpy 사용): 목록대로 Blender 객체 생성. Blender 안에서 시험
- 미리보기 모드(경량 에셋, EEVEE 또는 Workbench, 960px)와 최종 모드(렌더용 에셋, Cycles)
- 렌더 묶음 만들기: `scene.blend` + `manifest.json`(필요한 라이브러리 파일과 해시) + `render_job.json`(⑤ 지시서)

비범위
- 클라우드 실행 (⑤), 비교 이미지 (⑥)
- 정밀 조명 시뮬레이션, 조감도, 애니메이션
- 디자이너가 Blender에서 손댄 내용을 장면 명세로 되돌리기 (2단계)

## 3. 입력 / 출력

- 입력: `scene.json`(리비전 하나), `Library`, 설정(해상도, 샘플 수 등)
- 출력: `data/projects/<pid>/blend/rev-NNNN.blend`, `.../bundle/rev-NNNN/`(묶음), 미리보기 PNG
- 명령:
  - `interior3d assemble <scene.json> [--preview] [--bundle]` (내부에서 `blender --background --python ...` 실행)
  - `interior3d preview <scene.json> --camera CAM-01` → `renders/rev-NNNN/preview_CAM-01.png`

## 4. 기능 요구사항

공통
- FR-1 mm → m 변환은 이 모듈에서만 (`/1000`). Blender 장면 단위는 미터, 단위 배율 1
- FR-2 Blender 객체 이름 = 장면 명세 id (`W-001`, `D-001`, `R-001_floor`, `R-001_ceiling`, `F-001`, `B-001`, `CAM-01`). 컬렉션: `Walls`, `Openings`, `Rooms`, `Furniture`, `Builtins`, `Lights`, `Cameras`, `Shell`(실과 벽 사이 틈으로 빛이 새지 않게 막는 윗면·아랫면)
- FR-3 같은 장면 명세를 두 번 조립하면 같은 결과 (객체 이름·개수·위치 동일)
- FR-4 장면 명세를 조립 전에 `validate_semantics`로 검사, 실패면 중단

벽·바닥·천장·개구부
- FR-5 벽: 외곽 다각형을 `height`만큼 올린 입체. 맞닿는 벽 사이에 틈·겹침 면이 보이지 않게 (겹치는 벽은 합치거나 겹친 부분을 정리)
- FR-6 문·창 자리: 벽에서 (폭 × 벽두께+20mm × `head−sill`) 상자를 빼서 구멍. 불리언은 적용(apply)까지 해서 저장
- FR-7 문·창 자체: 에셋 코드가 없으면 기본 프리셋 (문 = 문틀 + 문짝, 창 = 창틀 + 유리 + 중간 창살). 문은 닫힌 상태
- FR-8 바닥: 실 외곽 다각형, Z=0. 천장: 실 외곽, Z=`ceiling_height`, 아래를 향함. 우물천장·내림천장 영역은 그 영역만 높이를 바꾸고 옆면 생성 (안팎으로 겹치면 안쪽 우선). `ceiling_parts`는 천장 마감의 덩어리로 더하고, `cove_light`는 위를 비춘다 (밝기 `cove_light_w_m`)
- FR-9 벽 마감은 실마다 그 실을 향한 벽면에만 적용 (`finish_overrides` 우선). 벽 두께 안쪽·바깥 면은 기본 회색

붙박이
- FR-10 붙박이는 치수만으로 생성: 몸통 + `door_count`개의 문짝(균등 분할, 3mm 틈) + 하부장·아일랜드는 상판(두께 20mm, 앞으로 20mm 돌출) + 하부장 걸레받이(높이 100, 50 들어감). 문짝 면은 `front_edge`
- FR-11 Geometry Nodes 노드 그룹이나 Python 생성 중 선택 가능. 단, 장면 명세의 값만 바꿔 다시 만들 수 있어야 함

가구
- FR-12 `Library.resolve`로 경로를 얻어 GLB 가져오기. 같은 코드가 여러 번 나오면 한 번만 가져와 인스턴스로 배치(용량 절약)
- FR-13 위치·회전: 장면 명세의 `position`, `rotation` 그대로 (에셋은 이미 원점=바닥면 중심, 정면=-Y로 정리되어 있음)
- FR-14 색상 변형: 변형의 `material_slot` 재질의 기본색을 `color_hex`로 바꾼 재질 사본 사용 (원본 에셋 재질은 바꾸지 않음)
- FR-15 `asset_code`가 없거나(해석 직후 가구), 라이브러리에 없거나 draft인 코드: 최종 모드에서는 회색 상자(`BOX-GRAY`) + 경고 `SCENE-010`, 미리보기 모드에서는 draft도 사용. 상자 크기는 가구의 `size`(W, D, H), 없으면 500mm 정육면체. 화면 이름표에 `label`(예: 책장)을 씀
- FR-15b `mount: ceiling` 가구(천장형 에어컨 등)는 윗면을 그 실의 천장 아랫면에 붙인다
- FR-15c 조명: 장면 명세에 `lights`가 있으면 그 위치에 종류별 조명(다운라이트 = 작은 원형 면광원, 방등 = 사각 면광원, 펜던트 = 천장에서 600mm 내린 점광원, 라인 = 긴 면광원)을 두고 `color_temp_k`로 색을 정한다. 조명이 없는 실에는 기본 조명을 하나 둔다. 도면 조명이 적게 읽힌 실은 바닥 1㎡당 최소 밝기(`room_w_m2`)까지 올린다. 밝기는 종류별 설정값 (와트를 그대로 쓰지 않음)
- FR-15d `finish_notes`는 조립에 쓰지 않는다 (⑦에서 사람이 마감재를 고를 때 참고용)

재질
- FR-16 마감재: basecolor/normal/roughness 이미지로 Principled BSDF. 무늬 크기는 실제 크기 기준(객체 좌표 또는 UV를 m 단위로 맞추고 `tile_width/height`로 배율). 1m 바닥에 600mm 타일이면 1.67장이 보여야 함
- FR-17 페인트·`#RRGGBB`: 단색 + 광택값
- FR-18 색 관리: AgX(Blender 기본), 노출은 조명 프리셋별 설정값

조명·카메라·렌더 설정
- FR-19 조명 프리셋 4종(`day`, `evening`, `warm`, `cool`): 하늘(Sky Texture) + 해, 바깥을 보는 창마다 면광원(창 크기), 실마다 천장 면광원. 방위는 읽지 않으므로 해는 가장 넓은 실의 큰 창 쪽에서 비스듬히 비춘다. 프리셋 값은 `scene_builder/presets.toml`에 두고 코드에 박지 않음
- FR-20 카메라: `position`, `target`, `lens_mm`. `vertical_correction`이면 카메라를 수평으로 두고 시프트(shift_y)로 목표를 화면에 넣어 수직선이 서게(2점 투시)
- FR-21 렌더 설정은 장면 명세 `render` 값. 최종: Cycles + GPU(가능하면 OptiX) + 노이즈 제거. 미리보기: 설정 `render.preview_engine` 또는 `--engine` (기본 Workbench, EEVEE는 조명까지 표시)

묶음
- FR-22 `bundle/rev-NNNN/`: `scene.blend`(라이브러리 파일은 `//library/<kind>/<CODE>/...` 상대 경로로 연결, 포함하지 않음), `manifest.json`(`[{path, sha256, bytes}]`), `render_job.json`
- FR-23 경로는 모두 상대 경로. 절대 경로(예: `C:\Users\...`)가 `.blend`에 남으면 실패로 처리

## 5. 경고 코드

| 코드 | 수준 | 뜻 |
|---|---|---|
| SCENE-001 | error | 장면 명세 검증 실패 |
| SCENE-010 | warn | 가구 에셋 없음 또는 미승인 → 회색 상자 |
| SCENE-011 | warn | 마감재 코드 없음 → 기본 마감 |
| SCENE-020 | warn | 가구가 벽·다른 가구와 50mm 넘게 겹침 |
| SCENE-021 | warn | 카메라가 벽·가구 안 또는 실 밖에 있음 |

## 6. 외부 도구·라이브러리

- Blender 5.2 LTS (`bpy`), glTF 가져오기(Blender 내장)
- 계획 층: `shapely`, `numpy` (Blender 내장 Python에서도 돌아야 하므로 Blender에 같은 버전 설치 방법을 `tests/blender/README.md`에 적음)

## 7. 작업 순서 (PR 단위 제안)

1. 계획 층 + 벽·바닥·천장·개구부 → AT-1~7
2. 붙박이·가구·재질 → AT-8~13
3. 조명·카메라·묶음·미리보기 → AT-14~20

## 8. 자동 테스트 통과 조건 (AT)

계획 층은 `tests/unit/scene_builder/`(pytest), 실행 층은 `tests/blender/`(Blender 백그라운드). 장면은 `schemas/examples/`의 예시와 ①의 합성 도면 결과, 에셋은 테스트에서 만든 상자 GLB.

계획 층
- AT-1 `01-single-room.json` 계획: 벽 4, 바닥 1, 천장 1, 개구부 2, 단위가 m (벽 W-001 길이 4.3m ±0.001)
- AT-2 개구부 빼기 상자의 크기·위치·회전이 장면 명세와 ±1mm
- AT-3 붙박이 B-001(하부장): 문짝 4개, 폭 합 + 틈 = 전체 폭 ±1mm, 상판 높이 = 850+20mm
- AT-4 우물천장: R-001 천장 영역에서 우물 부분 Z = 2.5m, 나머지 2.35m
- AT-5 마감재 우선순위: W-005의 R-001 쪽 면 = `WL-STONE-02`, R-002 쪽 면 = `#F2EFE9`
- AT-6 같은 장면 두 번 계획 → 결과 완전히 같음
- AT-7 카메라 시프트 계산: 수직 보정 시 카메라 회전 X = 90도(수평), 목표점이 화면 안

실행 층 (Blender)
- AT-8 `02-living-kitchen.json` 조립: 장면 명세의 모든 id가 Blender 객체 이름으로 존재, 컬렉션 구성 FR-2대로
- AT-9 창 WIN-001 중심에서 벽 법선 방향으로 쏜 광선(ray_cast)이 벽을 통과(구멍 있음). 창 옆 300mm 지점은 벽에 맞음
- AT-10 벽 W-001 경계 상자 = 장면 명세 외곽 + 높이, ±1mm
- AT-11 가구 F-001 위치·회전 ±1mm/±0.1도, 경계 상자 크기 = 라이브러리 치수 ±1mm, 같은 코드 2회 배치 시 메시 데이터 1개 공유
- AT-12 색상 변형: F-001의 `fabric` 재질 기본색이 `charcoal` 색(`03-...rev2.json`), 원본 재질은 변하지 않음
- AT-13 마감재 무늬 크기: 600×600mm 타일 재질을 1m×1m 바닥에 깔고 위에서 렌더한 64px 이미지에서 반복 주기가 기대값 ±5%
- AT-14 조명 프리셋 4종 각각 오류 없이 적용, 광원 개수 = 하늘 1 + 해 1 + 창 개수 + 실 개수
- AT-15 Workbench 320×180 렌더가 오류 없이 PNG 생성, 이미지가 단색이 아님(표준편차 > 5)
- AT-16 저장한 `.blend`에 절대 경로 없음, 묶음의 `manifest.json` 해시가 실제 파일과 일치
- AT-17 없는 가구 코드 → 회색 상자 + `SCENE-010`, 조립은 계속
- AT-18 가구 겹침 테스트 장면에서 `SCENE-020` 1건
- AT-19 같은 장면 두 번 조립 → 객체 이름·위치 목록 동일
- AT-20 `02-living-kitchen.json` 미리보기(EEVEE 960px, 경량 에셋) 시간을 기록하고, 개발 PC에서 60초 이내. (사무실 PC 실측은 HC-3)

## 9. 사람 확인 기준 (HC)

- HC-1 합성 도면과 예시 장면을 미리보기로 렌더해, 벽·문·창 위치가 평면도와 일치하는지 디자이너가 확인
- HC-2 샘플 프로젝트 첫 투시도(⑤ 이후)를 디자인 책임자가 4주차 리뷰에서 평가. 지적 사항을 `docs/reports/review-week4.md`에 기록
- HC-3 사무실 PC에서 미리보기 1장 시간 측정 (목표 수십 초)
- HC-4 디자이너가 `.blend`를 열어 객체 이름과 컬렉션이 이해하기 쉬운지 확인

## 10. 완료 정의

- AT 전부 통과, HC-1·HC-4 확인, HC-2·3은 4주차에 기록

## 사용법

```bash
# Blender 찾는 순서: 설정 paths.blender_bin > BLENDER_BIN > PATH의 blender > paths.blender_python / BLENDER_PYTHON (bpy가 설치된 Python)
interior3d assemble scene.json --preview                 # → blend/rev-NNNN.blend + renders/rev-NNNN/preview_overview.png
interior3d assemble scene.json --camera overview --camera CAM-01
interior3d preview scene.json --camera CAM-01            # .blend 저장 없이 미리보기만
```

`overview`는 천장을 숨기고 위에서 비스듬히 내려다본 미리보기(빈 공간 확인용, 장면에는 남기지 않음).

### 2주차 구현 범위 (작업 순서 1 + 미리보기)

- 계획 층 `scene_builder/plan.py`: 벽(외곽 올림, 면마다 그 실의 마감), 개구부 구멍 상자, 기본 문(문틀+문짝)·창(창틀+유리+창살), 바닥·천장·우물천장 옆면, 붙박이(몸통·문짝·상판·걸레받이), 가구 회색 상자(천장형은 천장에 붙임), 조명, 카메라 2점 투시
- 실행 층 `scene_builder/blender/`: 컬렉션 7개, 불리언 적용, 재질(미리보기 색은 `presets.toml`), Workbench 미리보기, `.blend` 저장
- 통과: AT-1~7 (`tests/unit/scene_builder`), AT-8, 9, 10, 15, 16(절대 경로만), 19 (`tests/blender`)
- AT-20 참고: 클라우드 작업 환경(GPU 없음, 소프트웨어 OpenGL)에서 `02-living-kitchen` EEVEE 960px 35초, Workbench 1초 미만. 실제 도면 2(객체 197개) 조립+미리보기 3장 3.6초

### 3주차 구현 범위 (작업 순서 2·3: 가구와 마감재)

- 라이브러리 가구 배치: 같은 코드는 메시 하나를 함께 쓴다. 색상 변형은 그 객체의 재질만 바꾸고 직물 결은 살린다. 천장형은 에셋 높이로 천장에 붙인다
- 마감재 이미지를 실제 무늬 크기로 깐다 (바닥·벽·천장·붙박이). 페인트는 색과 광택
- 코드가 없거나 승인 전이면 가구는 회색 상자 + `SCENE-010`, 마감은 기본 색 + `SCENE-011`(새 코드). `--preview`에서는 검수 대기 에셋도 쓰고 경량 모델로 그린다
- `SCENE-020`: 가구끼리 또는 가구와 벽이 50mm 넘게 겹치면 경고. 식탁·책상 밑에 들어간 의자는 정상으로 본다
- 미리보기를 밝게 하고 `overview`를 더 위에서 내려다보게 바꿔, 앞쪽 벽에 가구가 가리지 않게 함
- 통과: AT-11, 12, 13, 17 (`tests/blender/test_library_assets.py`), AT-17, 18 (`tests/unit/scene_builder`)
- 아직: 조명 프리셋(AT-14), 묶음 manifest(AT-16 나머지), 사무실 PC 시간(AT-20, HC-3), 문·창 `asset_code` 배치

### 4주차 구현 범위 (작업 순서 3: 조명·카메라·묶음)

- 조명 프리셋 4종(`presets.toml [lighting.*]`): 하늘, 해, 바깥 창 면광원, 실 조명, 노출, 흰색 기준. 창유리는 빛을 통과시키고 비스듬히 볼 때만 반사한다
- `interior3d assemble <scene.json> --bundle` → `bundle/rev-NNNN/` (`scene.blend`, `library/`, `manifest.json`, `render_job.json`)
- 실제 도면 2에서 나온 문제 수정: 실 외곽과 벽 사이 틈으로 하늘이 보임 → `Shell`, 시점이 가구 안에 있음 → ①의 시점 초안을 바꾸고 `SCENE-021`을 가구까지 넓힘
- 지시서와 다른 점
  - FR-22: 가구 GLB는 Blender가 메시로 읽어 들이므로 `scene.blend` 안에 들어간다. `manifest.json`에는 마감재 이미지만 적힌다. RunPod로 전환할 때 `scene.blend` 업로드 크기를 확인해야 한다
  - AT-14의 "창 개수"는 바깥을 보는 창만 센다. 실과 실 사이의 창(거실↔발코니)에 햇빛 광원을 두면 사실과 다르다
- 통과: AT-14, 16, 20(기록) (`tests/blender/test_final_render.py`). AT-20: GPU 없는 클라우드 작업 환경에서 EEVEE 960px 43.5초. 개발 PC 실측은 아직
- 아직: 문·창 `asset_code` 배치, HC-2·3
- 낮 프리셋은 실내 조명 색온도를 흰색 기준 쪽으로 당긴다(`lamp_adapt`). 창에서 먼 주방이 주황색으로 물드는 것을 줄이기 위함이다. 저녁 프리셋은 도면 색온도 그대로 쓴다
