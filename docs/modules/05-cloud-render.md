# 모듈 ⑤ 최종 렌더 (render_cloud) 작업 지시서

> **2027-01-02 변경**: 사무실 PC GPU가 RTX 3060 Ti(VRAM 8GB)로 확인되어, 4주차에는 **사무실 PC 렌더를 먼저** 만든다. RunPod는 아래 "전환 기준"에 걸릴 때 만든다. 이 문서의 FR·AT에 붙은 **[PC]** 는 4주차 범위, **[RunPod]** 는 전환할 때 만드는 범위이고, 표시가 없으면 둘 다 해당한다.

## 1. 목적

④가 만든 렌더 묶음을 Blender Cycles로 렌더해 투시도를 만들고, 걸린 시간과 비용을 기록한다. 기본은 사무실 PC GPU이고, 부족할 때만 RunPod 클라우드 GPU를 쓴다. RunPod를 쓸 때는 서버가 반드시 꺼지게 한다.

### RunPod로 전환하는 기준 (제안값, 4주차 실측 후 확정)

같은 샘플 프로젝트를 사무실 PC에서 렌더해 아래 중 하나라도 해당하면 RunPod를 만든다.
- FHD 256샘플 1장이 10분을 넘고, 샘플을 줄이면 화질이 모자람 (사용자 가이드의 "시점당 수 분"을 지킬 수 없음)
- 메모리 대책(FR-15)을 써도 메모리 부족으로 실패함
- 렌더 중 디자이너가 같은 PC에서 작업하기 어려움

### 메모리 참고값 (2027-01-02, Blender 5.2.6 측정)

서로 다른 가구 40종(각 30만 면, 이미지 3장)을 한 장면에 넣었을 때 이미지 메모리는 2K 이미지 1.9GB, 4K 이미지 약 7.5GB(10종 1.88GB를 4배로 환산)이고 형상은 0.2GB였다. 탐색 구조(BVH)·렌더 버퍼·노이즈 제거·Windows 화면이 쓰는 메모리는 빠진 값이다. 따라서 2K는 8GB에 들어갈 것으로 보고, 모든 가구가 4K면 대책 없이는 위험하다.

## 2. 범위 / 비범위

포함
- [RunPod] 실행 방식 선택과 구성 (아래 FR-1)
- 렌더 작업자(worker) 작업 처리 스크립트. [RunPod] Blender 5.2 LTS가 든 Docker 이미지
- [RunPod] 라이브러리 파일 동기화(없는 것만 올리기), 작업 제출·상태 확인·결과 내려받기·취소
- 비용 기록(`cost_guard`), 시간 제한, 실패 시 재시도 1회
- [PC] 같은 작업자 스크립트를 사무실 PC GPU로 돌리는 기본 방식

비범위
- 장면 만들기 (④), 비교 이미지 (⑥), 렌더 대기열 화면 (⑦)

## 3. 입력 / 출력

입력: `bundle/rev-NNNN/` (④): `scene.blend`, `manifest.json`, `render_job.json`

`render_job.json` (이 모듈이 정의하는 계약):
```json
{
  "job_id": "p1-rev0003-20261215T1420",
  "project_id": "example-living-kitchen",
  "revision": 3,
  "blend": "scene.blend",
  "cameras": ["CAM-01", "CAM-02"],
  "width": 1920, "height": 1080,
  "engine": "CYCLES", "samples": 256, "denoise": true,
  "device": "OPTIX",
  "timeout_minutes": 30
}
```

출력: `data/projects/<pid>/renders/rev-NNNN/<CAM>.png`, `render_result.json`
```json
{ "job_id": "...", "status": "done|failed|timeout|cancelled",
  "cameras": { "CAM-01": { "seconds": 142.3, "file": "CAM-01.png" } },
  "gpu": "RTX 4090", "billed_seconds": 380, "cost_usd": 0.06,
  "uploaded_bytes": 1048576, "error_ko": null }
```

PC 렌더 결과에는 `target`, `gpu_memory_mb`(`before`·`peak`·`total`, PC 전체 사용량), 시점별 `gpu_memory_peak_mb`·`cycles_memory_mb`, 실제로 쓴 방식 `device`, 드라이버 버전 `driver`, `retries`, `texture_limit_px`, `notices`(아래 경고 코드)가 더 들어간다.

명령: `interior3d render <bundle_dir> [--cameras CAM-01,CAM-02] [--target local|runpod] [--estimate]`. `--cameras`에 가구 번호(`F-010`)를 쓰면 그 가구를 비스듬히 앞에서 본 확인용 그림을 만든다(장면 명세에는 저장하지 않음). `--target`을 생략하면 설정 `[render] target`(기본 `local`). PC 렌더의 `cost_usd`와 `billed_seconds`는 0

## 4. 기능 요구사항

- FR-1 [RunPod] 실행 방식: 전환할 때 RunPod **Serverless 엔드포인트(사용자 정의 작업자, 작업이 없으면 0대로 줄어듦)** 와 **필요할 때 켜고 끄는 Pod** 두 방식을 공식 문서(docs.runpod.io)로 비교해, 비용·시작 시간·구현 난이도를 `docs/reports/runpod-choice.md`에 쓰고 사람 승인을 받는다. 기본 추천은 Serverless (끄는 것을 잊을 위험이 없음). 이후 FR은 두 방식 모두에 적용
- FR-2 [RunPod] 라이브러리 저장: RunPod 네트워크 볼륨(또는 S3 호환 저장소)에 `library/`를 두고, `manifest.json`의 sha256과 비교해 없는 파일만 올린다. 같은 장면을 두 번 렌더하면 두 번째 업로드는 `scene.blend`뿐
- FR-3 [RunPod] RunPod 호출은 `render_cloud/runpod_client.py`의 클라이언트 하나로만. 키는 환경변수 `RUNPOD_API_KEY`
- FR-4 작업자(`render_cloud/worker/handler.py`): 묶음을 받아 카메라별로 렌더 → PNG 반환·저장. GPU 종류와 카메라별 시간을 기록. [RunPod] Docker 이미지 정의는 `render_cloud/worker/Dockerfile`
- FR-5 [RunPod] 서버 끄기 보장: 작업이 정상·실패·시간 초과·중단(Ctrl+C) 어느 쪽으로 끝나도 취소/종료 요청을 보낸다 (try/finally). Pod 방식이면 끝난 뒤 Pod 상태가 꺼짐인지 다시 확인
- FR-6 시간 제한: `timeout_minutes` 넘으면 취소, 상태 `timeout`, 그때까지 나온 카메라 이미지는 받음
- FR-7 [RunPod] 재시도: 네트워크 오류·작업자 시작 실패만 1회 재시도. 렌더 자체 오류(Blender 오류)는 재시도 안 함
- FR-8 [RunPod] 비용: 제출 전 `--estimate`와 같은 방식으로 예상 비용을 `cost_guard.reserve`, 끝나면 RunPod가 알려 준 과금 시간 × 단가로 `commit`. 단가는 설정값
- FR-9 오류 문구는 한국어로 `render_result.json`의 `error_ko`에 (예: "클라우드 GPU가 부족해 시작하지 못했습니다. 잠시 후 다시 시도하세요.")
- FR-10 [PC] `local`: 같은 `handler.py`를 사무실 PC Blender로 실행. OptiX를 쓰고, GPU를 찾지 못하면 조용히 CPU로 바꾸지 말고 드라이버 확인 안내와 함께 실패 처리 (CPU는 테스트에서 `device: "CPU"`로 명시할 때만)
- FR-11 받은 PNG 크기가 `width×height`와 다르면 실패 처리
- FR-12 [PC] 한 번에 작업 하나만 렌더. 시간 초과·취소·Ctrl+C 때 Blender 프로세스가 남지 않게 끝낸다
- FR-13 [PC] 카메라마다 걸린 시간, GPU 이름, 최대 GPU 메모리 사용량을 `render_result.json`에 기록 (전환 판단 자료)
- FR-14 [PC] 렌더 전 점검: Blender 버전, OptiX GPU 인식, 남은 GPU 메모리. 문제가 있으면 한국어로 안내
- FR-15 [PC] 메모리 부족이면 이미지 최대 크기를 2K로 제한해 1회만 다시 시도하고, 낮춘 사실을 결과에 남긴다
- FR-16 [PC] 드라이버가 OptiX 렌더 코드를 준비하지 못하면(`Failed to load OptiX kernel`, `OPTIX_ERROR_*`) 같은 GPU에서 CUDA로 1회 다시 렌더하고, 이유와 드라이버 업데이트 방법을 `RENDER-013`으로 알린다. CUDA는 미리 만들어진 커널을 써서 이 단계를 거치지 않는다. CUDA도 안 되면 `RENDER-014`로 실패하며 CPU로는 바꾸지 않는다. 처음부터 CUDA를 쓰려면 `--device CUDA` 또는 설정 `[render] device`

### 경고 코드

| 코드 | 수준 | 뜻 |
|---|---|---|
| RENDER-001 | error | OptiX를 쓸 수 있는 GPU 없음 |
| RENDER-002 | error | Blender 5.2보다 낮은 버전 |
| RENDER-003 | error | 묶음 파일이 없거나 바뀜 (manifest 해시 불일치) |
| RENDER-004 | error | 시간 초과 |
| RENDER-005 | error | 이미지를 줄여도 GPU 메모리 부족 |
| RENDER-006 | error | 이 PC에서 다른 렌더가 도는 중 |
| RENDER-007 | error | 취소함 |
| RENDER-008 | error | 없는 시점 이름이나 가구 번호 |
| RENDER-009 | error | Blender 오류 (`render.log` 확인) |
| RENDER-010 | warn | GPU 메모리 부족으로 이미지 크기를 줄여 다시 렌더함 |
| RENDER-011 | warn | 렌더 전 남은 GPU 메모리가 적음 |
| RENDER-012 | error | PNG 크기가 작업 값과 다름 |
| RENDER-013 | warn | OptiX 준비에 실패해 CUDA로 렌더함 (드라이버 업데이트 안내) |
| RENDER-014 | error | CUDA도 드라이버 문제로 실패 |

## 5. 외부 도구·라이브러리

- RunPod (Serverless 또는 Pod), Docker, Blender 5.2 LTS 리눅스판, `httpx`

## 6. 자동 테스트 통과 조건 (AT)

`tests/unit/render_cloud/`는 `FakeRunPodClient`(응답 `testdata/fixtures/runpod/*.json`)로, 작업자는 `tests/blender/`에서 시험.

- AT-1 [RunPod] 업로드 동기화: 원격에 파일 3개 중 2개가 이미 있으면 1개만 업로드. 해시가 다르면 다시 업로드
- AT-2 [RunPod] 정상 흐름: 제출 → 진행 중 → 완료 가짜 응답에서 카메라별 PNG 저장, `render_result.json` 스키마대로, 장부에 비용 1줄
- AT-3 [RunPod] 서버 끄기 보장: (a) 정상 완료 (b) 렌더 오류 (c) 시간 초과 (d) 클라이언트 쪽 예외 발생, 네 경우 모두 취소/종료 요청이 정확히 1번 이상 호출됨
- AT-4 시간 초과(PC는 가짜 Blender 프로세스로): 가짜 시계로 31분 경과 시 `timeout`, 완료된 카메라 이미지는 저장됨
- AT-5 [RunPod] 재시도: 시작 실패 1회 후 성공 → 성공 처리, 재시도 1회만. Blender 오류는 재시도 0회
- AT-6 [RunPod] 예산 한도 직전이면 제출하지 않음 (가짜 클라이언트 호출 0회), `error_ko`에 이유
- AT-7 잘못된 크기의 PNG를 받으면 실패 처리
- AT-8 (Blender) 작업자 `handler.py`를 로컬에서 `01-single-room` 묶음으로 실행 → 320×180 PNG 생성 (Cycles CPU, 샘플 4)
- AT-9 로그·결과 파일에 API 키 없음
- AT-10 [RunPod] (live, 사람 허락 후) 실제 RunPod로 `02-living-kitchen` FHD 1장 렌더. 걸린 시간, 과금 시간, 비용을 PR에 기록하고, 끝난 뒤 RunPod 화면에서 실행 중인 작업자·Pod가 0인지 확인
- AT-11 [PC] 정상 흐름: 가짜 Blender 프로세스로 카메라별 PNG 저장, `render_result.json`의 비용 0, RunPod 클라이언트 호출 0회
- AT-12 [PC] OptiX GPU가 없다는 응답이면 CPU로 렌더하지 않고 `failed` + 한국어 안내
- AT-13 [PC] 메모리 부족 1회 → 2K 제한으로 재시도해 성공, 결과에 기록. 두 번째도 부족하면 `failed`, 재시도 1회만
- AT-14 [PC] 취소·예외 때 Blender 프로세스가 종료됨
- AT-15 [PC] OptiX 커널 오류 → 남은 카메라만 CUDA로 다시 렌더해 성공, 결과에 `device: CUDA`와 안내. CUDA도 실패하면 `failed` + 드라이버 안내, 재시도 1회만

## 7. 사람 확인 기준 (HC)

- HC-1 [RunPod] `docs/reports/runpod-choice.md`를 사람이 읽고 방식 승인
- HC-2 [RunPod] RunPod 대시보드에서 렌더 후 켜져 있는 GPU가 없음을 확인 (1주일 동안 매일)
- HC-3 [PC] RTX 3060 Ti PC에서 샘플 프로젝트 FHD 3~5장을 렌더해 시간·최대 메모리·화질을 기록하고, 위 전환 기준으로 RunPod가 필요한지 결정
- HC-4 [RunPod] FHD 1장 평균 시간·비용이 PoC 명세 예상(수 분, 장당 몇 센트)과 크게 다르지 않은지 확인

## 8. 완료 정의

- 4주차 [PC]: AT-4, 7, 8, 9, 11~14 통과, HC-3 기록
- 전환할 때 [RunPod]: AT-1~3, 5, 6 통과, AT-10 기록, HC-1 승인
- [RunPod] 작업자 Docker 이미지 빌드·배포 방법을 `render_cloud/worker/README.md`에 단계별로 작성

## 사용법 [PC]

```bash
interior3d assemble scene.json --bundle                  # → bundle/rev-NNNN/
interior3d render bundle/rev-0000 --cameras CAM-01       # → renders/rev-0000/CAM-01.png + render_result.json
interior3d render bundle/rev-0000                        # 모든 시점
```

`project run`의 "투시도 만들기" 단계도 같은 렌더를 시점마다 부르고, 기록은 `render_result_<시점>.json`에 남긴다.

### 4주차 구현 범위 [PC]

- `render_cloud/local.py`(실행·감시·재시도), `render_cloud/gpu.py`(nvidia-smi), `render_cloud/worker/handler.py`(Blender 안 진입점)
- `handler.py`는 `bpy`를 직접 쓰지 않고 `scene_builder/blender/final_render.py`를 부른다 (CLAUDE.md의 `bpy` 위치 규칙과 FR-4를 함께 지키기 위함)
- 통과: AT-4, 7, 9, 11~14 (`tests/unit/render_cloud`), AT-8 (`tests/blender/test_final_render.py`)
- RTX 3060 Ti 첫 실행(2027-01-02)에서 OptiX 커널을 불러오다 `OPTIX_ERROR_INTERNAL_COMPILER_ERROR`로 실패했다. 그래서 FR-16을 더했다. CUDA 렌더와 실제 메모리 부족 문구, 시간·메모리 값은 아직 이 PC에서 확인 전이다 (HC-3)
