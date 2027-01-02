# 인테리어 CAD→3D 자동화 (1단계 PoC)

디자이너가 그린 DWG 도면(평면도+입면도)과 메이커 제공 사진만으로, 3D 모델링을 직접 하지 않고 고객 상담용 투시도와 "수정 전·후" 비교 이미지를 만드는 시스템입니다.

개발은 Claude Code가 이 저장소의 문서를 읽고 모듈별로 진행합니다. 사람이 할 일은 각 모듈의 "사람 확인 기준"을 보고 결과물을 승인하는 것입니다.

## 처음 읽을 문서

| 문서 | 내용 | 주 독자 |
|---|---|---|
| [docs/windows-local-setup.md](docs/windows-local-setup.md) | 내 Windows PC에서 지금까지 만든 기능(도면 해석·3D 장면·미리보기)을 설치하고 돌려 보는 순서 | 사람 확인 담당 |
| [docs/user-guide.md](docs/user-guide.md) | 시스템 완성 후 디자이너·상담 직원의 실제 작업 절차 (사진 폴더·파일 이름 규칙 포함) | 디자이너, 상담 직원 |
| [CLAUDE.md](CLAUDE.md) | Claude Code가 매번 지켜야 할 규칙 (폴더, 버전, 테스트 명령, 금지 사항) | Claude Code |
| [docs/roadmap.md](docs/roadmap.md) | 모듈 개발 순서, 주차별 일정, 각 단계에서 사람이 확인할 것 | 모두 |
| [docs/architecture.md](docs/architecture.md) | 전체 구조, 모듈 사이의 데이터 흐름, 저장 위치 | 개발 |
| [docs/scene-spec.md](docs/scene-spec.md) | 모든 모듈이 공유하는 "장면 명세" 파일 설명 | 개발 |
| [docs/layer-rules.md](docs/layer-rules.md) | 시스템이 회사 DWG를 그대로 읽는 방법 (레이어 대응표, 도면 구조) | 개발자, 디자인 책임자 |
| [docs/testing.md](docs/testing.md) | 테스트 방식과 테스트 자료 폴더 구조 | 개발 |
| [docs/modules/](docs/modules/) | 모듈 8개의 작업 지시서 (테스트 통과 조건 포함) | Claude Code |

## 모듈 8개

1. [도면 해석기](docs/modules/01-plan-parser.md): DWG → 장면 명세(JSON)
2. [에셋 생성기](docs/modules/02-asset-generator.md): 메이커 사진 → 3D 가구(Tripo API), 마감재 재질
3. [에셋 라이브러리](docs/modules/03-asset-library.md): 승인된 에셋 저장·검색
4. [장면 조립기](docs/modules/04-scene-assembler.md): 장면 명세 + 라이브러리 → Blender 장면
5. [최종 렌더](docs/modules/05-cloud-render.md): 사무실 PC GPU로 투시도 렌더 (부족하면 RunPod)
6. [비교 이미지 합성](docs/modules/06-compare-image.md): 수정 전·후 나란히 비교 이미지
7. [운영 화면](docs/modules/07-web-console.md): 디자이너용·상담용 웹 화면
8. [프로젝트 관리자](docs/modules/08-project-manager.md): 진행 단계 관리·재실행, 프로젝트 정보·변경 이력, 자연어 수정

## 확정된 기술 선택

- 3D 프로그램: Blender 5.2 LTS + Python (렌더는 Cycles)
- 도면 읽기: ODA File Converter 또는 LibreDWG(DWG→DXF) + ezdxf
- 사진→3D: Tripo API 단일 (Meshy 사용 안 함, Hunyuan3D 사용 금지)
- 렌더 GPU: 사무실 PC(RTX 3060 Ti) 먼저, 부족하면 RunPod 클라우드
- 결과물: 투시도(PoC는 가로 1920px로 시작) + 나란히 비교 이미지
