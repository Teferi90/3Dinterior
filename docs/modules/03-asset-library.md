# 모듈 ③ 에셋 라이브러리 (library) 작업 지시서

## 1. 목적

승인된 가구·마감재·페인트 에셋을 코드명으로 저장·검색하고, 다른 모듈이 "코드명 → 파일 경로·치수·변형"을 한 줄로 얻을 수 있게 한다.

## 2. 범위 / 비범위

포함
- 폴더 저장 구조(`data/library/<kind>/<CODE>/asset.json` + 파일), 검색용 SQLite 색인
- 등록(초안), 승인, 반려, 폐기(retired), 조회, 검색, 색인 재생성
- 운영 화면용 검색: 종류·분류·이름·메이커, 그리고 "크기가 비슷한 가구 먼저"와 "이 자리에 들어가는가" 판정
- RunPod 저장소와 동기화할 파일 목록 제공 (실제 업로드는 ⑤)

비범위
- 에셋 생성 (②), 화면 (⑦), 사용자 권한

## 3. 입력 / 출력

- 원본은 언제나 각 폴더의 `asset.json` ([`schemas/asset.schema.json`](../../schemas/asset.schema.json)). SQLite 색인은 이것으로부터 언제든 다시 만들 수 있는 사본
- 파이썬 API (`library/__init__.py`):

```python
lib = Library(root: Path)
lib.next_code(kind, category) -> str        # 다음 코드명 (예: SOFA-A03)
lib.add_draft(asset: dict, files: dict[str, Path]) -> Asset      # 파일 복사 + 검증
lib.approve(code, by: str) / lib.reject(code, reason) / lib.retire(code)
lib.get(code) -> Asset                     # 없으면 AssetNotFound
lib.resolve(code, variant=None) -> Resolved  # 렌더용·미리보기용 경로, 치수, 변형 색
lib.search(kind=None, category=None, text=None, status="approved") -> list[Asset]
lib.similar(code, limit=20) -> list[Asset]  # 같은 분류, 치수 차이 작은 순
lib.fits(code, footprint_mm: tuple[w, d], margin_mm=0) -> bool
lib.suggest(label: str, size_mm: tuple[w, d, h] | None, limit=10) -> list[Asset]  # 도면 이름 문자·크기로 추천 (⑦ D-1b)
lib.reindex() / lib.verify() -> list[Problem]
lib.files_for_scene(scene) -> set[Path]     # 장면에 필요한 파일 목록 (⑤가 업로드)
```

- 명령: `interior3d library init|list|show <CODE>|approve <CODE>|reject <CODE> --reason ...|verify|reindex`

## 4. 기능 요구사항

- FR-1 코드명 규칙은 스키마 패턴. 같은 코드 중복 등록은 거부 (새 형태면 새 코드)
- FR-1b 코드명 자동 부여 `next_code`: 분류별 앞부분(sofa→`SOFA`, chair→`CHAIR`, table→`TABLE`, dining_table→`DTABLE`, bed→`BED`, shelf→`SHELF`, lighting→`LAMP`, appliance→`APPL`, deco→`DECO`; 마감재 floor→`FL`, wall→`WL`, ceiling→`CL`, tile→`TL`, film→`FM`; 페인트→`PT`) + 일련번호. 가구는 `A01`…`A99`, `B01`… 순서, 마감재·페인트는 `<앞부분>-<영문 이름 약어 최대 6자, 없으면 GEN>-<2자리>`. 폐기(retired)된 코드도 다시 쓰지 않음. 분류↔앞부분 표는 설정 파일로 바꿀 수 있게. 사람이 코드명을 직접 지정하면 중복만 검사
- FR-2 `add_draft`는 스키마 검사 후 파일을 폴더로 복사하고 `asset.json`의 파일 경로를 상대 경로로 기록. 검사 실패 시 폴더를 남기지 않음 (원자적: 임시 폴더에 만든 뒤 이름 바꾸기)
- FR-3 상태 변화: draft → approved | rejected, approved → retired. 그 외는 거부. 장면에서 쓰는 것은 approved만 (`resolve`는 draft도 돌려주되 `is_approved=False` 표시, ④ 미리보기에서 검수용으로 쓰기 위함)
- FR-4 `similar`: 같은 `category`, 점수 = |Δwidth| + |Δdepth| + 0.5×|Δheight| 작은 순
- FR-5 `fits`: 가로·깊이가 footprint + margin 이하면 True (90도 회전 허용 여부는 인자)
- FR-6 `resolve`: 변형이 없거나 이름이 틀리면 기본 변형 + 경고 `LIB-010`
- FR-7 `verify`: 파일 누락, 스키마 위반, 색인과 폴더 불일치를 찾아 목록으로 돌려줌
- FR-8 동시성: 운영 화면과 명령줄이 동시에 써도 깨지지 않게 파일 잠금 사용 (PoC는 사용자 1~2명)
- FR-9 기본 마감 `FL-DEFAULT`, `PT-WHITE-01`과 회색 상자 가구 `BOX-GRAY`를 `library init` 때 자동 등록
- FR-10 `suggest`: 도면 이름 문자(예: `책장`, `냉장고`)를 에셋 이름·분류·별칭과 비교하고(분류 별칭표는 설정 파일, 예: 책장→shelf, 냉장고→appliance), 크기를 주면 W·D·H 차이가 작은 순으로 정렬. 승인된 에셋만. AI 호출 없음

## 5. 자동 테스트 통과 조건 (AT)

`tests/unit/library/`, 임시 폴더 사용. 예시 자료는 `schemas/examples/assets/`.

- AT-1 예시 3종 등록 → `get`으로 같은 내용, 파일이 폴더 안에 있음
- AT-1b `next_code`: 빈 라이브러리 소파 → `SOFA-A01`, `SOFA-A99`까지 있으면 → `SOFA-B01`, `SOFA-A02`가 retired여도 건너뜀, 동시에 두 번 불러도 서로 다른 코드
- AT-2 스키마 위반 에셋 등록 시 예외, 폴더에 흔적 없음
- AT-3 중복 코드 등록 거부
- AT-4 상태 변화 규칙: 허용된 4가지만 성공, 나머지는 예외
- AT-5 `search(status="approved")`는 draft를 돌려주지 않음. 텍스트 검색은 한국어 이름·메이커·모델명 부분 일치
- AT-6 `similar`: 소파 5개(치수 다름) 중 기준 소파와 가까운 순서가 기대 순서와 같음
- AT-7 `fits`: 경계값(정확히 같은 크기 = True, 1mm 초과 = False), 회전 허용 시 가로·깊이 바꿔 판정
- AT-8 `resolve`: 없는 변형 → 기본 변형 + `LIB-010`
- AT-9 색인 파일을 지운 뒤 `reindex` → 검색 결과가 지우기 전과 같음
- AT-10 `verify`: 일부러 파일 하나를 지우면 문제 1건 보고
- AT-11 에셋 1,000개 색인 상태에서 `search` 1회 100ms 이내
- AT-12 `files_for_scene(schemas/examples/02-living-kitchen.json)`이 장면에 쓰인 코드의 렌더용 파일만 돌려줌

## 6. 사람 확인 기준 (HC)

- HC-1 `interior3d library list` 출력이 한국어로 읽기 쉬움 (코드, 이름, 상태, 치수)

## 7. 완료 정의

- AT 전부 통과, ②와 ④가 이 API만으로 에셋에 접근 (폴더 경로를 직접 조립하지 않음)

## 사용법

```bash
interior3d library init                  # 폴더와 기본 에셋 4개 (FL-DEFAULT, PT-WHITE-01, FM-WHITE-01, BOX-GRAY)
interior3d library list                  # 코드, 이름, 상태, 치수
interior3d library show SOFA-A01
interior3d library approve SOFA-A01      # 검수 대기 → 승인. reject, retire도 있음
interior3d library verify                # 파일 누락·형식·색인 검사
```

### 3주차 구현 범위

- `src/interior3d/library/`: 파일 저장소 + SQLite 색인, 코드 부여, 상태 전환, 검색·비슷한 에셋·자리 맞춤·추천, 장면별 파일 목록
- 통과: AT-1~12 (`tests/unit/library`)
- ⑧은 `LibraryCatalog`로 이 라이브러리를 쓴다 (자리보다 큰 가구, 없는 코드, 없는 색상은 변경을 거절)
- 지시서의 빈 곳을 이렇게 정함: AT-4의 네 번째 상태 전환은 "반려 → 검수 대기"(다시 만들기). 해석기의 붙박이 기본 마감이 `FM-WHITE-01`이라 기본 에셋에 넣음
- `model.glb`는 표준 glTF(Y가 위, m)로 저장한다. Blender로 가져오면 Z가 위, 정면이 -Y가 된다
