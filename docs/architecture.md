# 시스템 구조

## 데이터 흐름

```
 [DWG 도면] ──① 도면 해석기──▶ [장면 명세 JSON] ◀──⑧ 프로젝트 관리자(상담 변경·자연어 수정 = 새 리비전) ◀── ⑦ 운영 화면
                                      │
 [메이커 사진] ──② 에셋 생성기──▶ ③ 에셋 라이브러리
                                      │
                       ④ 장면 조립기 (장면 명세 + 라이브러리 → .blend)
                                      │
                       ⑤ 최종 렌더 (사무실 PC GPU, 부족하면 RunPod, Cycles) → 투시도 PNG
                                      │
                       ⑥ 비교 이미지 합성 (리비전 A vs B) → 비교 PNG

 ⑧ 프로젝트 관리자: 위 단계를 순서대로 실행·검사·기록하고, 모든 새 리비전(상담 변경, 자연어 수정, 되돌리기)을 만드는 유일한 창구
```

핵심 원칙은 **장면 명세(JSON)가 유일한 기준**이라는 것입니다. Blender 파일은 언제든 장면 명세에서 다시 만들어지는 결과물이고, 상담 중 변경은 장면 명세의 새 리비전을 만드는 것으로만 이루어집니다.

## 모듈과 계약

| 모듈 | 읽는 것 | 쓰는 것 | 계약 파일 |
|---|---|---|---|
| ① 도면 해석기 | DWG/DXF | `scene.json` (리비전 0) | `schemas/scene.schema.json` |
| ② 에셋 생성기 | 접수 파일 `intake.json` + 사진 (⑦ 화면·엑셀·AI 자동 채우기로 만듦) | 에셋 초안 (GLB, 재질 이미지) + 라이브러리 등록 요청 | `schemas/asset.schema.json` |
| ③ 에셋 라이브러리 | 에셋 초안 | `data/library/` + 색인 | `schemas/asset.schema.json` |
| ④ 장면 조립기 | `scene.json` + 라이브러리 | `.blend`, 렌더 묶음(bundle) | 위 두 스키마 |
| ⑤ 클라우드 렌더 | 렌더 묶음 | 시점별 PNG + 비용 기록 | `render_job.json` (모듈 5 지시서) |
| ⑥ 비교 이미지 | PNG 2장 + 리비전의 `changes` | 비교 PNG | `scene.schema.json`의 `revision` |
| ⑦ 운영 화면 | ⑧의 상태·정보, 라이브러리 | 사람의 조작을 ⑧·②·③ 함수 호출로 | 위 모두 |
| ⑧ 프로젝트 관리자 | 모든 단계 결과 | `project.json`(장부), `events.jsonl`(기록), 새 리비전 | `schemas/project.schema.json` |

모듈끼리는 함수를 직접 부르기보다 **파일(계약)로 주고받는 것을 기본**으로 합니다. 그래야 모듈을 따로 만들고 따로 시험할 수 있습니다. 모든 모듈은 `interior3d` 명령줄로도 단독 실행할 수 있어야 합니다.

```
interior3d parse      <dwg|dxf> --out data/projects/<pid>/scene/rev-0000.json
interior3d asset gen  <사진폴더> [--dry-run]
interior3d asset finish <사진폴더>
interior3d library    list|show|approve|reject ...
interior3d assemble   <scene.json> [--bundle] [--preview]
interior3d render     <bundle_dir> [--cameras CAM-01,CAM-02] [--target local]
interior3d compare    <before.png> <after.png> --revision <rev.json> --out <compare.png>
interior3d serve      # 운영 화면
```

## 실행 위치

| 작업 | 위치 |
|---|---|
| 도면 해석, 장면 조립, 마감재 변환, 비교 이미지, 운영 화면 | 사무실 PC (CPU) |
| 사진→3D 생성 | Tripo API |
| 제품 정보 AI 자동 채우기, 자연어 수정 (선택) | Claude API |
| 미리보기 렌더 (수십 초) | 사무실 PC, Blender EEVEE 또는 Workbench, 저해상도, 경량 에셋 |
| 최종 투시도 렌더 | 사무실 PC GPU(RTX 3060 Ti 8GB), Blender Cycles. 부족하면 RunPod GPU ([기준](modules/05-cloud-render.md)) |

## 저장 위치 (`data/`, Git 제외)

```
data/
  intake/<intake_id>/          # 에셋 등록 접수 (사진 + intake.json, 3D 생성 전까지)
  library/
    index.sqlite                 # 검색용 색인 (원본은 각 에셋 폴더의 asset.json)
    furniture/<CODE>/asset.json, model.glb, model_lowpoly.glb, thumb.png, source/*.jpg
    finish/<CODE>/asset.json, basecolor.png, normal.png, roughness.png, thumb.png
    paint/<CODE>/asset.json
  projects/<project_id>/
    project.json                 # 프로젝트 장부: 단계 상태, 원본 도면, 버전별 에셋·설정, 결과물 (⑧만 씀)
    events.jsonl                 # 작업 기록 (추가만)
    input/                       # 원본 DWG, 변환한 DXF
    scene/rev-0000.json ...      # 장면 명세 리비전 (rev-0000 = 도면에서 처음 만든 것)
    blend/rev-0003.blend
    renders/rev-0003/<camera_id>.png, preview_<camera_id>.png
    compare/rev-0001_vs_rev-0003_<camera_id>.png
  ledger.jsonl                   # 비용 장부 (Tripo, RunPod 호출마다 한 줄)
  logs/
```

## 공통 부품 (`src/interior3d/common/`)

- `settings.py`: `config/settings.toml` + 환경변수 읽기. 예시는 `config/settings.example.toml`
- `scene_model.py`: `scene.schema.json`과 일치하는 pydantic 모델, 읽기·쓰기·검증 함수
- `cost_guard.py`: 돈 드는 호출 전 `reserve(provider, est_usd)`, 후 `commit(actual_usd)`. 월 합계가 경고선($100)을 넘으면 경고, 한도($130)에 닿으면 `BudgetExceeded` 예외
- `warnings.py`: 사용자 표시용 경고 `{code, level: info|warn|error, message_ko, ref}`
- `ids.py`: id 규칙 (`W-001`, `D-001`, `WIN-001`, `R-001`, `F-001`, `B-001`, `CAM-01` 등)

공통 부품은 로드맵 0단계(기반 작업)에서 먼저 만듭니다.

## 설정 예시 (`config/settings.example.toml`)

```toml
[defaults]
ceiling_height_mm = 2400
door_height_mm = 2100
window_sill_mm = 900
window_head_mm = 2100
eye_height_mm = 1500

[render]
width_px = 1920          # 4K로 올릴 때 3840
height_px = 1080
samples = 256
preview_width_px = 960

[budget]
monthly_warn_usd = 100
monthly_limit_usd = 130

[tripo]
api_key_env = "TRIPO_API_KEY"
max_retries_per_asset = 3

[spec_extract]
enabled = false          # AI 자동 채우기. 켜려면 true + ANTHROPIC_API_KEY
model = ""               # 사용할 Claude 모델 id (개발 시점의 공식 문서에서 확인)

[nl_edit]
enabled = false          # 자연어 수정. 켜려면 true + ANTHROPIC_API_KEY
model = ""

[runpod]
api_key_env = "RUNPOD_API_KEY"
max_job_minutes = 30
```

## 보안

- API 키는 `.env` 또는 `config/settings.toml`에만 둡니다. 둘 다 Git에서 제외됩니다
- 운영 화면은 PoC 동안 사내망에서만 접속합니다. 간단한 공유 비밀번호 1개로 보호합니다
- 메이커 사진을 외부 AI 서비스에 올려도 되는지는 사람이 확인한 뒤에 실제 생성을 돌립니다
