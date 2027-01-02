# 모듈 ⑧ 프로젝트 관리자 (project) 작업 지시서

## 1. 목적

프로젝트마다 (가) 전체 작업이 어느 단계까지 진행됐는지와 다음에 할 일을 알려 주고, 단계마다 결과를 자동으로 검사하고, 실패하면 그 단계부터 다시 실행하게 하며, (나) 프로젝트에 속한 모든 정보(원본 도면, 장면 명세 버전, 프로젝트 파일, 사용 에셋, 재질·디자인 설정, 결과물, 변경 이력)를 한 장부로 관리한다. (다) 상담 화면의 변경과 자연어 수정 명령을 받아 새 버전을 만드는 **유일한 창구**다.

## 2. 범위 / 비범위

포함
- 프로젝트 장부 `project.json` ([`schemas/project.schema.json`](../../schemas/project.schema.json)) 읽기·쓰기
- 작업 기록 `events.jsonl` (한 줄에 사건 하나, 추가만 하고 고치지 않음)
- 단계 관리: 단계 상태, 입력 해시로 "바뀐 것만 다시", 실패 단계부터 재실행, 뒤 단계 "다시 필요" 표시
- 단계별 자동 검사
- 변경 적용 `apply_changes` (상담 화면, 자연어 수정, 되돌리기 모두 이것을 씀)
- 자연어 수정: 문장 → 변경 제안 → 사람 확인 → 적용
- 에셋 변경 감지: 사용 중인 에셋이 바뀌면 관련 결과물을 "옛 에셋 기준"으로 표시
- 프로젝트 보관(zip 내보내기)

비범위
- 각 단계의 실제 처리 (①~⑥이 함). 이 모듈은 순서대로 부르고 결과를 검사·기록만
- 화면 (⑦이 이 모듈의 함수를 불러 보여 줌)
- 여러 사용자 권한, 여러 프로젝트 동시 실행 (PoC는 한 번에 한 작업)

## 3. 단계 정의

| 순서 | id | 이름(화면) | 누가 | 실행 | 입력 해시 대상 | 자동 검사 | 완료 후 "다음 할 일" 안내 |
|---|---|---|---|---|---|---|---|
| 1 | `upload` | 도면 올리기 | 디자이너 | - | 원본 파일 | 파일 열림, 확장자 dwg/dxf | "도면 읽기를 누르세요" |
| 2 | `parse` | 도면 읽기 | 시스템 | ① | 활성 원본 해시 + 해석기 버전 | 스키마·의미 검사 통과, error 수준 경고 0 | "경고 N건을 확인하세요" |
| 3 | `review_warnings` | 경고 확인 | 디자이너 | - | parse 결과 | 사람이 최종 평면과 경고를 보고 "확인함"을 누름 | "가구 지정과 에셋 준비 상태를 확인하세요" |
| 4 | `assets` | 가구·마감 지정, 에셋 준비 | 시스템+디자이너 | ③ | 장면의 코드 목록 + 각 에셋 해시 | 사용 코드 모두 approved, 코드 없는 가구는 디자이너가 지정하거나 "회색 상자로 둠"을 확인 | "가구 N개 지정 필요" 또는 "에셋 N개 등록 필요" + 목록 |
| 5 | `cameras` | 시점 정하기 | 디자이너 | - | 카메라 목록 | 카메라 1개 이상, 벽 안·실 밖 아님 | "미리보기를 누르세요" |
| 6 | `assemble` | 3D 장면 만들기 | 시스템 | ④ | 장면 명세 해시 + 에셋 해시 + 조립기 버전 | `.blend` 생성, 절대 경로 없음, 객체 id 모두 존재 | - (자동으로 다음) |
| 7 | `preview` | 미리보기 | 시스템 | ④ | assemble 결과 + 카메라 | 카메라별 PNG, 단색 아님 | "투시도 만들기를 누르세요" |
| 8 | `render` | 투시도 만들기 | 시스템 | ⑤ | assemble 결과 + 렌더 설정, **카메라별** | 카메라별 PNG 크기 일치 | "결과를 확인하세요" |
| 9 | `review_result` | 결과 확인 | 디자이너 | - | render 결과 | 사람이 "승인" | "상담에 쓸 수 있습니다" |

- 상태: `pending`(대기), `running`(진행 중), `done`(완료), `failed`(실패), `needs_human`(사람 확인 필요), `outdated`(앞 단계가 바뀌어 다시 필요), `skipped`
- 비교 이미지(⑥)는 단계가 아니라 상담 중 요청 작업으로 다룬다 (결과는 `outputs`에 기록)

## 4. 입력 / 출력

- 출력 파일: `data/projects/<pid>/project.json`, `data/projects/<pid>/events.jsonl`
- 파이썬 API (`project/__init__.py`):

```python
pm = ProjectManager(data_dir, modules)      # modules = ①~⑥ 함수 묶음 (테스트에서 가짜로 교체)
pm.create(name, client=None) -> pid
pm.add_source(pid, file_path, by) -> source_id      # 원본 도면 등록 (이름·해시 기록, 덮어쓰지 않음)
pm.status(pid) -> ProjectStatus                     # 단계별 상태 + 다음 할 일 + 막힌 이유
pm.run(pid, from_stage=None, until=None) -> RunResult   # 사람 확인 단계나 실패에서 멈춤
pm.confirm(pid, stage_id, by, note=None)            # 사람 확인 단계 완료
pm.apply_changes(pid, base_revision, changes, by, via, label=None, request_text=None) -> int  # 새 버전 번호
pm.restore(pid, revision, by) -> int                # 옛 버전 내용으로 새 버전
pm.history(pid) -> list[Event]
pm.info(pid) -> ProjectInfo                         # 파일, 버전별 에셋·설정, 결과물 목록
pm.check_assets(pid) -> list[StaleOutput]           # 에셋 변경 감지
pm.export(pid, out_zip) -> Path
nl = NaturalLanguageEditor(pm, library, client)
nl.propose(pid, text, base_revision) -> Proposal    # 적용하지 않음
```

- 명령: `interior3d project create|status|run [--from STAGE]|confirm STAGE|history|info|export <pid>`, `interior3d project furniture <pid> [--room 거실]`(가구 번호 목록), `interior3d project change <pid> F-010 asset_code SOFA-A01`, `interior3d project edit <pid> "거실 바닥을 그레이 타일로"` (제안 표시 후 y/n)

## 5. 기능 요구사항

장부와 기록
- FR-1 `project.json`은 이 모듈만 쓴다. 쓰기는 임시 파일에 쓴 뒤 이름 바꾸기(원자적), 프로젝트별 파일 잠금
- FR-2 모든 변화(도면 등록, 단계 시작·끝·실패, 사람 확인, 새 버전, 결과물, 되돌리기, 내보내기)를 `events.jsonl`에 `{at, by, type, stage?, revision?, detail_ko}`로 추가
- FR-3 원본 도면은 `input/S-NNN_<원래 이름>`으로 보관하고 원래 이름을 장부에 남긴다. 같은 이름으로 다시 올려도 새 `source_id`
- FR-4 새 버전마다 `assets_used`(코드, 변형, 에셋 해시, 쓰는 객체. 대상은 가구·문·창의 에셋 코드와, `#RRGGBB`를 뺀 모든 마감 코드: 실 바닥·벽·천장, 벽면 `finish_overrides`, 붙박이 문짝·상판)와 `design`(실·부위별 마감, 조명, 해상도, 카메라)을 장면 명세에서 계산해 기록
- FR-5 결과물마다 `outputs`에 버전·시점·크기·작업 id·비용을 기록. ⑤⑥이 결과를 돌려주면 이 모듈이 등록

단계 관리
- FR-6 `run`은 `from_stage`(없으면 처음 끝나지 않은 단계)부터 순서대로 실행. 각 단계는 입력 해시가 마지막 성공 때와 같고 상태가 `done`이면 건너뜀
- FR-7 단계가 끝나면 자동 검사(3장 표)를 돌리고 결과를 `checks`에 저장. 하나라도 실패면 `failed` + `error_ko` + `next_action_ko`, 그 자리에서 멈춤
- FR-8 사람 확인 단계(`review_warnings`, `cameras`, `review_result`)에 닿으면 `needs_human`으로 두고 멈춤. `confirm`으로만 넘어감
- FR-9 앞 단계 입력이 바뀌면 뒤 단계를 모두 `outdated`로: 도면 다시 올림 → `parse`부터, 새 버전(상담·자연어) → `assets`부터(마감·가구만 바뀌었으면 `cameras`는 유지하고 `assemble`부터), 에셋 해시 변경 → `assets`부터
- FR-10 `render`는 카메라별로 상태를 둔다. 다시 실행하면 실패하거나 바뀐 카메라만 렌더 (장부 `stages[].cameras`, project 스키마 1.1)
- FR-11 단계 실행 중 프로그램이 꺼졌다 켜지면 `running`이 남은 단계를 `failed`("중간에 멈췄습니다")로 바꾸고 그 단계부터 다시 실행할 수 있게 함
- FR-12 재시도 횟수(`attempts`)를 기록. 같은 단계 3회 연속 실패면 `next_action_ko`에 "관리자에게 문의" 안내
- FR-13 `status`의 안내 문구는 비개발자가 읽고 바로 행동할 수 있는 한국어 한 문장

변경 적용 (모든 새 버전의 단일 창구)
- FR-14 `apply_changes`: `changes`는 `[{target, field, to}]`. 허용 필드는 `scene.schema.json`의 `revision.changes.field` 목록뿐. 벽·문·창·치수·실 경계·천장고는 거부하고 "도면에서 디자이너가 수정해야 합니다" 안내
- FR-15 바꿀 값 검사: 에셋 코드는 라이브러리에 approved로 있어야 하고, 가구 교체는 `Library.fits`를 통과해야 하며(도면 치수는 어림값이라 설정 `[project] fit_margin_mm`만큼 커도 됨, 기본 50), 변형 id는 그 에셋에 있어야 함. `#RRGGBB`는 대문자로 정규화
- FR-16 통과하면 부모 버전을 복사해 바꾸고 `revision.changes`(from/to/label_ko 자동 생성)를 채워 `scene/rev-NNNN.json`으로 저장, 장부·기록 갱신, 단계 `outdated` 처리, `current_revision` 이동
- FR-17 `restore(rev)`: 그 버전 내용으로 새 버전 생성 (`via: restore`), 옛 파일은 그대로

자연어 수정
- FR-18 `NaturalLanguageEditor.propose`: Claude API에 (1) 허용 필드 목록 (2) 현재 장면 요약(실 이름, 부위별 현재 마감 이름, 가구 이름·코드·색상) (3) 요청과 관련된 라이브러리 후보(분류·이름으로 미리 검색한 목록, 코드·이름·치수) (4) 사용자 문장을 보내고, 정해진 JSON(`{changes:[{target, field, to, reason_ko}], questions_ko:[], refused_ko:[]}`)으로 받는다
- FR-19 받은 제안은 FR-14·15와 같은 검사를 거친다. 검사에 걸린 항목은 제안에서 빼고 이유를 붙인다. 적용은 하지 않는다
- FR-20 화면·명령줄은 제안을 "거실 바닥: 오크 강마루 → 그레이 타일 (FL-GRAY-03)"처럼 보여 주고, 사람이 확인하면 `apply_changes(via="natural_language", request_text=원문)`
- FR-21 애매하면 질문으로 돌려준다 (예: "그레이 타일이 2종 있습니다. 600각과 300각 중 무엇인가요?"). 벽 이동·창 크기 같은 도면 변경 요청은 `refused_ko`로 안내
- FR-22 클라이언트는 `NLEditClient` 하나로만, 모델은 설정값, 키는 `ANTHROPIC_API_KEY`, 비용은 `cost_guard`. 설정에서 끄면 기능이 숨겨짐 (`[nl_edit] enabled`)
- FR-23 외부로 보내는 내용은 장면 요약과 라이브러리 이름뿐. 고객 이름·도면 파일·사진은 보내지 않음

에셋 변경 감지
- FR-24 `check_assets`: 각 버전의 `assets_used.asset_hash`와 현재 라이브러리 해시를 비교. 다르면 그 버전에서 나온 결과물에 `stale: true`, 현재 버전이면 `assets` 단계를 `outdated`로

## 6. 경고·오류 코드

| 코드 | 수준 | 뜻 |
|---|---|---|
| PROJ-001 | error | 장부 파일 손상 (최근 기록으로 복구 안내) |
| PROJ-010 | error | 단계 자동 검사 실패 |
| PROJ-011 | warn | 같은 단계 3회 연속 실패 |
| PROJ-020 | error | 허용되지 않은 변경 (도면 변경 필요) |
| PROJ-021 | error | 바꿀 에셋이 없음·미승인·자리에 안 들어감 |
| PROJ-030 | warn | 자연어 요청을 이해하지 못함 또는 질문 필요 |
| PROJ-040 | info | 에셋이 바뀌어 옛 결과물이 있음 |

## 7. 작업 순서 (PR 단위 제안)

1. 장부·기록·`create`·`add_source`·`status` + `apply_changes`·`restore` (0단계 직후. 모듈 ⑦보다 먼저)
2. 단계 실행기(`run`, 검사, outdated 전파). 처음에는 가짜 모듈로, ①~⑥이 완성될 때마다 실제 모듈 연결
3. 자연어 수정, 에셋 변경 감지, 내보내기

## 8. 자동 테스트 통과 조건 (AT)

`tests/unit/project/`. ①~⑥은 가짜 모듈(성공·실패를 지정 가능), Claude API는 `FakeNLEditClient`(응답 `testdata/fixtures/nl_edit/*.json`).

장부와 기록
- AT-1 `create` → `add_source` → 장부가 `project.schema.json`과 일관성 검사(`tests/unit/test_schema_examples.py`의 규칙) 통과, 원래 파일 이름 보존
- AT-2 같은 이름으로 두 번 올리면 `S-001`, `S-002` 두 항목, 옛 파일 그대로
- AT-3 작업 기록: 아래 AT 전체를 돌린 뒤 `events.jsonl`이 시간 순서이고 모든 줄이 JSON
- AT-4 장부 쓰기 중 예외를 일부러 내도 기존 `project.json`이 깨지지 않음

단계 관리
- AT-5 가짜 모듈 모두 성공: `run` → `review_warnings`에서 `needs_human`으로 멈춤 → `confirm` → `cameras`에서 멈춤 → `confirm` → `review_result`에서 멈춤. 각 단계 `checks` 기록
- AT-6 `render`가 실패하게 한 뒤 `run(from_stage="render")` → 앞 단계는 다시 호출되지 않음(가짜 모듈 호출 횟수로 확인)
- AT-7 입력이 같으면 `run`을 두 번 해도 두 번째는 모든 단계 건너뜀 (호출 0회)
- AT-8 도면 다시 올림 → `parse`부터 뒤 단계 모두 `outdated`
- AT-9 마감재만 바꾼 새 버전 → `cameras`는 `done` 유지, `assemble` 이후 `outdated`
- AT-10 카메라 3개 중 1개 렌더 실패 → 다시 실행 시 그 카메라만 렌더
- AT-11 `running` 상태로 남긴 장부를 열면 `failed`("중간에 멈췄습니다")로 바뀜
- AT-12 같은 단계 3회 연속 실패 → `PROJ-011`, 안내 문구 변경
- AT-13 `status`의 모든 `next_action_ko`가 비어 있지 않은 한국어 문장 (사람 확인·실패 상태일 때)

변경 적용
- AT-14 바닥 마감 교체 `apply_changes` → 새 버전 파일, `changes`의 from/to/label_ko 자동 생성, 부모 파일 그대로, `current_revision` 이동
- AT-15 벽 외곽·문 폭·천장고 변경 → `PROJ-020`, 파일 변화 없음
- AT-16 미승인 에셋, 자리에 안 들어가는 가구, 없는 변형 → `PROJ-021`
- AT-17 `restore(0)` → 새 버전 내용이 버전 0과 같고(`revision` 제외) `via: restore`
- AT-18 버전별 `assets_used`·`design`이 장면 명세와 일치 (`schemas/examples/02`, `03`으로 확인)

자연어 수정
- AT-19 "거실 바닥을 그레이 타일로" (가짜 응답) → 제안 1건, 적용 전에는 파일 변화 없음, 확인 후 `via: natural_language`와 원문 기록
- AT-20 가짜 응답이 허용되지 않은 필드나 없는 코드를 넣으면 제안에서 빠지고 이유가 붙음
- AT-21 "거실 벽을 1m 옮겨줘" → `refused_ko`에 도면 수정 안내, 제안 0건
- AT-22 후보가 2개인 가짜 응답 → `questions_ko` 1건
- AT-23 Claude API로 보낸 요청 본문에 고객 이름·파일 경로·API 키가 없음
- AT-24 설정에서 끄면 외부 호출 0회, "사용 안 함" 오류

에셋 변경·보관
- AT-25 에셋 해시를 바꾸면 그 에셋을 쓴 버전의 결과물만 `stale: true`, `PROJ-040`
- AT-26 `export` zip에 장부, 기록, 원본 도면, 모든 버전 장면 명세, 결과물이 들어 있고 에셋 원본(GLB)은 목록만

## 9. 사람 확인 기준 (HC)

- HC-1 디자이너가 프로젝트 상태 화면만 보고 다음에 무엇을 해야 하는지 알 수 있음 (설명 없이)
- HC-2 렌더를 일부러 실패시킨 뒤 "여기부터 다시"로 복구해 봄
- HC-3 상담 직원이 자연어로 5가지 요청(바닥, 벽 색, 소파 교체, 소파 색, 조명 분위기)을 해 보고, 제안이 의도와 맞은 비율을 기록
- HC-4 프로젝트 정보 화면에서 "이 비교 이미지가 어느 버전, 어떤 자재로 만들어졌는지"를 디자이너가 찾을 수 있음

## 10. 완료 정의

- AT 전부 통과, ⑦이 ①~⑥을 직접 부르지 않고 이 모듈의 `run`·`apply_changes`만 부름
- HC-1·2·4 확인, HC-3은 6주차 평가에서 기록
