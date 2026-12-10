# 모듈 ⑤ 클라우드 렌더 연동 (render_cloud) 작업 지시서

## 1. 목적

④가 만든 렌더 묶음을 RunPod 클라우드 GPU로 보내 Blender Cycles로 투시도를 렌더하고, 이미지를 받아 오고, 서버가 반드시 꺼지게 하며, 사용 시간과 비용을 기록한다. 사무실 PC GPU가 매우 저사양이라 최종 렌더는 모두 여기서 한다.

## 2. 범위 / 비범위

포함
- RunPod 실행 방식 선택과 구성 (아래 FR-1)
- 렌더 작업자(worker): Blender 5.2 LTS가 든 Docker 이미지 + 작업 처리 스크립트
- 라이브러리 파일 동기화(없는 것만 올리기), 작업 제출·상태 확인·결과 내려받기·취소
- 비용 기록(`cost_guard`), 시간 제한, 실패 시 재시도 1회
- 같은 작업자 스크립트를 사무실 PC에서 그대로 돌리는 `--local` 모드 (테스트와 비상용)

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

명령: `interior3d render <bundle_dir> [--cameras CAM-01,CAM-02] [--local] [--estimate]`

## 4. 기능 요구사항

- FR-1 실행 방식: 1주차에 RunPod **Serverless 엔드포인트(사용자 정의 작업자, 작업이 없으면 0대로 줄어듦)** 와 **필요할 때 켜고 끄는 Pod** 두 방식을 공식 문서(docs.runpod.io)로 비교해, 비용·시작 시간·구현 난이도를 `docs/reports/runpod-choice.md`에 쓰고 사람 승인을 받는다. 기본 추천은 Serverless (끄는 것을 잊을 위험이 없음). 이후 FR은 두 방식 모두에 적용
- FR-2 라이브러리 저장: RunPod 네트워크 볼륨(또는 S3 호환 저장소)에 `library/`를 두고, `manifest.json`의 sha256과 비교해 없는 파일만 올린다. 같은 장면을 두 번 렌더하면 두 번째 업로드는 `scene.blend`뿐
- FR-3 RunPod 호출은 `render_cloud/runpod_client.py`의 클라이언트 하나로만. 키는 환경변수 `RUNPOD_API_KEY`
- FR-4 작업자(`render_cloud/worker/handler.py`): 묶음을 받아 카메라별로 렌더 → PNG 반환·저장. GPU 종류와 카메라별 시간을 기록. Docker 이미지 정의는 `render_cloud/worker/Dockerfile`
- FR-5 서버 끄기 보장: 작업이 정상·실패·시간 초과·중단(Ctrl+C) 어느 쪽으로 끝나도 취소/종료 요청을 보낸다 (try/finally). Pod 방식이면 끝난 뒤 Pod 상태가 꺼짐인지 다시 확인
- FR-6 시간 제한: `timeout_minutes` 넘으면 취소, 상태 `timeout`, 그때까지 나온 카메라 이미지는 받음
- FR-7 재시도: 네트워크 오류·작업자 시작 실패만 1회 재시도. 렌더 자체 오류(Blender 오류)는 재시도 안 함
- FR-8 비용: 제출 전 `--estimate`와 같은 방식으로 예상 비용을 `cost_guard.reserve`, 끝나면 RunPod가 알려 준 과금 시간 × 단가로 `commit`. 단가는 설정값
- FR-9 오류 문구는 한국어로 `render_result.json`의 `error_ko`에 (예: "클라우드 GPU가 부족해 시작하지 못했습니다. 잠시 후 다시 시도하세요.")
- FR-10 `--local`: 같은 `handler.py`를 사무실 PC Blender로 실행 (CPU/저사양 GPU, 저해상도 테스트용)
- FR-11 받은 PNG 크기가 `width×height`와 다르면 실패 처리

## 5. 외부 도구·라이브러리

- RunPod (Serverless 또는 Pod), Docker, Blender 5.2 LTS 리눅스판, `httpx`

## 6. 자동 테스트 통과 조건 (AT)

`tests/unit/render_cloud/`는 `FakeRunPodClient`(응답 `testdata/fixtures/runpod/*.json`)로, 작업자는 `tests/blender/`에서 시험.

- AT-1 업로드 동기화: 원격에 파일 3개 중 2개가 이미 있으면 1개만 업로드. 해시가 다르면 다시 업로드
- AT-2 정상 흐름: 제출 → 진행 중 → 완료 가짜 응답에서 카메라별 PNG 저장, `render_result.json` 스키마대로, 장부에 비용 1줄
- AT-3 서버 끄기 보장: (a) 정상 완료 (b) 렌더 오류 (c) 시간 초과 (d) 클라이언트 쪽 예외 발생, 네 경우 모두 취소/종료 요청이 정확히 1번 이상 호출됨
- AT-4 시간 초과: 가짜 시계로 31분 경과 시 `timeout`, 완료된 카메라 이미지는 저장됨
- AT-5 재시도: 시작 실패 1회 후 성공 → 성공 처리, 재시도 1회만. Blender 오류는 재시도 0회
- AT-6 예산 한도 직전이면 제출하지 않음 (가짜 클라이언트 호출 0회), `error_ko`에 이유
- AT-7 잘못된 크기의 PNG를 받으면 실패 처리
- AT-8 (Blender) 작업자 `handler.py`를 로컬에서 `01-single-room` 묶음으로 실행 → 320×180 PNG 생성 (Cycles CPU, 샘플 4)
- AT-9 로그·결과 파일에 API 키 없음
- AT-10 (live, 사람 허락 후) 실제 RunPod로 `02-living-kitchen` FHD 1장 렌더. 걸린 시간, 과금 시간, 비용을 PR에 기록하고, 끝난 뒤 RunPod 화면에서 실행 중인 작업자·Pod가 0인지 확인

## 7. 사람 확인 기준 (HC)

- HC-1 `docs/reports/runpod-choice.md`를 사람이 읽고 방식 승인
- HC-2 RunPod 대시보드에서 렌더 후 켜져 있는 GPU가 없음을 확인 (1주일 동안 매일)
- HC-3 FHD 1장 평균 시간·비용이 PoC 명세 예상(수 분, 장당 몇 센트)과 크게 다르지 않은지 확인

## 8. 완료 정의

- AT-1~9 통과, AT-10 기록, HC-1 승인
- 작업자 Docker 이미지 빌드·배포 방법을 `render_cloud/worker/README.md`에 단계별로 작성
