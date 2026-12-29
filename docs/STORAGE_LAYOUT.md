# 저장소와 작업 데이터

2026-10-20 저장소 정리. 실행점은 `app.py`, 프론트 빌드 출력은 `web/`, 보조 실행기는 `scripts/`다.
`pipeline/paths.py`가 저장 위치의 유일한 정의다. `session_id` 및 API 이름은 호환을 위해 유지한다.

## 저장 위치

기본 데이터 홈은 `~/ComicTranslator`이며 `COMIC_TRANSLATOR_HOME` 환경변수 또는 코드 폴더의 `.env`로 바꾼다.

| 위치 | 보존 기준 |
|---|---|
| `projects/{id}/` | 사용자 작업물. input, work, output 포함하여 백업. 화자 지정·R별 번역 메모는 `work/speakers/` |
| `cache/input/` | 이전 프로젝트의 호환·대체 입력 사본. 신규 일반 페이지는 직접 참조 |
| `cache/cv/`, `cache/analysis/` | 재생성 가능한 분석 결과. 재생성 시 API 비용 발생 가능 |
| `cache/models/` | 모델 파일(LaMa, 글자 검출 comic-text-detector). 없으면 처음 쓸 때 다시 받음 |
| `glossaries/` | 작품 메모·용어집. 백업 |
| `inbox/image_generation/` | 외부 생성 결과 수신 |
| `exports/` | 내보낸 zip. config.json의 exports_dir로 위치 변경 가능 |
| `samples/` | 테스트 이미지. 코드에 포함하지 않음 |
| `legacy/` | 이전 출력과 검증 산출물. 원본을 삭제하지 않고 이전 |
| `backups/` | 이전 전 APFS 복제 백업. 삭제 결정은 사용자에게 맡김 |

일반 페이지는 원본 라이브러리를 직접 참조하고 분할·크롭은 프로젝트에 보관합니다. 가로 이미지 나누기가 만든 조각도 같은 프로젝트의 `input/`에 PNG로 보관합니다(별도 프로젝트를 만들지 않습니다).
이전 cache/input은 원본 미연결 시 대체 입력으로 남깁니다. 원본 연결 완료를 확인하기 전에는 삭제하지 마세요.
맥 미니에는 projects와 glossaries를 옮기고 **원본 연결**에서 이미 보유한 원본 폴더를 지정합니다.
기존 입력 사본과 CV·분석 캐시도 함께 옮기면 재연결 전 작업 및 캐시 재사용이 가능합니다.
자세한 이전 방법과 브라우저 업로드 예외는 [원본 참조 안내](INPUT_SOURCES.md)를 참고합니다.

배경 복원 데이터는 `projects/{id}/work/restore/{페이지}/`에 둡니다. `state.json`(확정 패치 목록), `patches/`(확정 패치 `*_patch.webp`와 마스크 `*_mask.png`),
`preview.webp`(확정 패치를 얹은 미리보기, 영역 분석 탭 "마스크"가 사용), `jobs/{작업 ID}/`(실행 후보)로 나뉩니다.
AI 글자 지우기 작업은 `jobs/` 안에 보낸 이미지(OpenAI는 `ai_erase_request`, Gemini는 `gemini_image_request`)와 후보(`crop_after`)를 남깁니다. 확정 패치의 `usage`에는 토큰 수와 추정 비용(실제 청구액이 아님)이 남습니다.
원본 라이브러리 등록은 `local/hosts/{호스트 ID 해시}/source_roots.json`이며, macOS 호스트 ID는 하드웨어 UUID입니다.

### 중간 이미지 형식과 용량 (2026-12-29)

확정 패치, `jobs/` 이미지, 미리보기는 무손실 WebP로 저장합니다. 받은 그림을 PNG로 두면 원본보다 몇 배 커지기 때문입니다. 이름과 형식은 `pipeline/image_store.py` 한 곳이 정합니다.

- 예전 PNG도 그대로 읽습니다. `state.json`의 키 이름은 `patch_png` 그대로이고, 적힌 이름의 파일이 없으면 같은 이름의 `.webp`나 `.png`를 찾습니다.
- 입력, 마스크, 분석 캐시는 바꾸지 않습니다. 모델에 보내는 요청도 PNG 그대로이고 디스크에 남기는 사본만 WebP입니다.
- 미리보기도 무손실입니다. 글자를 입힐 영역이 없는 쪽에서는 `scripts/series_batch.py`가 미리보기를 최종 출력으로 쓰기 때문입니다.
- `crop_after`와 확정 패치는 하드 링크로 한 번만 저장합니다. 저장은 늘 새 파일을 만들어 교체하므로 한쪽을 지우거나 고쳐도 다른 쪽은 그대로입니다. 하드 링크를 모르는 방법으로 폴더를 복사하면 두 파일로 늘어날 뿐 동작은 같습니다.

**작업 완료**(`pipeline/project_finish.py`)는 검토를 마친 프로젝트에서 비교·요청 이미지와 미리보기를 지웁니다. 확정 패치, 편집 상태, 마스크, 완성본, 입력은 남기고, 미리보기는 쪽을 열 때 다시 만듭니다. 다음 파일은 다시 만들 수 없거나 편집에 쓰여서 지우지 않습니다: 확정 패치가 직접 가리키는 파일, 패치로 저장된 적 없는 AI 결과, `scripts/sfx_draw.py --recompose`가 읽는 원본.

예전 프로젝트는 `scripts/migrate_images_to_webp.py`로 바꿉니다. 기본은 예상 절감량만 보여 주는 dry-run이고 `--apply`가 실제 변환입니다. 픽셀이 같은지 확인한 뒤에만 PNG를 지우며, 중간에 끊겨도 다시 실행하면 이어집니다.

## JSON 호환

새 manifest는 `project.json`이다. 기존 `session.json`도 읽으며 둘 다 있으면 project.json이 우선이다.
프로젝트 JSON의 파일 경로는 프로젝트 폴더 기준 상대 경로다. `pipeline/project_paths.py`가 저장/읽기 경계에서
변환하므로 실행 중 API 레코드는 절대 경로로 사용한다. 기존 절대 경로 JSON도 읽는다.
폰트 등 저장소 자원은 `@repo/Fonts/...`로 저장한다. 배경 복원의 patch_png와 mask_png는 원래대로 state.json 기준이다.
생성 이미지 후보는 원본·확정 출력과 별도로 projects/{id}/work/image_generation에 보관한다.

## 이전 및 복구

서버를 종료하고 다음 순서로 실행한다. 기본 실행과 --dry-run은 파일을 변경하지 않는다.

```sh
.venv/bin/python scripts/migrate_workspace.py --dry-run
.venv/bin/python scripts/migrate_workspace.py --apply
# 문제가 생겼다면 서버를 종료한 뒤 복구. 현재 이전본도 legacy 아래 보존한다.
.venv/bin/python scripts/migrate_workspace.py --rollback --apply
```

--apply는 같은 볼륨의 APFS clone 백업과 파일/링크 목록 확인을 완료해야 이동한다. 지원되지 않으면 중단한다.
목적지가 있으면 덮어쓰지 않는다. `migration.json`에 단계·완료된 이동·백업 위치를 기록한다.
이름 없는 171장 반복 프로젝트 중 최종 출력이 없는 중복을 legacy 대상으로 삼는다. 수동 가이드도 함께 보존한다.
출력이 있는 무명 프로젝트 `20260530_100023`은 이름을 바꾸거나 삭제하지 않고 보존한다.
`proof/src/`의 소스는 저장소에 남고, 나머지 proof 출력은 legacy/proof_outputs로 옮긴다.
`archive/` 자체 정리는 이번 범위에서 제외한다.

## 맥 미니 실행

1. 코드 저장소를 clone하고 `.venv`에 requirements.txt를 설치한다. frontend 빌드는 frontend/package.json 참고.
2. 데이터 홈 전체를 맥 미니의 ~/ComicTranslator로 복사한다. 다른 위치이면 COMIC_TRANSLATOR_HOME을 지정한다.
3. `.env`, `google-credentials.json`, 사용자 폰트는 별도로 복사한다. 공개 Git에는 넣지 않는다.
4. `.venv/bin/python app.py --no-browser --host 127.0.0.1 --port 7873`로 실행한다.
5. MCP는 `.venv/bin/python scripts/configure_editor_mcp.py`로 해당 머신의 경로를 등록한다.

현재 서버는 인증 없는 로컬 도구다. 원격 접속은 SSH 포트 전달을 이용하고 인터넷에 포트를 직접 공개하지 않는다.
기존 CLI의 --output은 명시적 사용자 경로를 계속 받는다. CLI 작업 중간값은 데이터 홈의 cli_work에 둔다.

이전 검증: 15개 활성 프로젝트와 출력 없는 중복 13개를 legacy에 보존. 최종 439장 해시 동일, 유료 호출 없이 신규 프로젝트 Step 2/3 및 이전 전후 렌더 픽셀 동일 확인. 기존 마스크 참조 누락은 별도 작업 기록에 남긴다. 임시 JSON 복사도 프로젝트 경계에서 상대 경로를 적용하며, 캐시의 동일성은 실행 경로를 해석한 값으로 비교한다.

Syncthing 현황(2026-10-21 MacBook 설정 확인, 2026-10-29부터 코드도 Syncthing 대신 GitHub push/pull로 관리): Developer만 공유하며 기존 temp_output/output/proof/archive/test_image1과 .venv/.git은 제외됩니다. 새 데이터 홈은 공유 범위 밖입니다. 코드 동기화와 별개로 데이터 홈을 직접 복사하거나 별도 공유해야 합니다. 실제 맥 미니 수신 여부는 여기서 확인하지 않았습니다.

2026-10-21: 기본·개발·선택 배치 의존성을 분리했습니다. LaMa 모델은 데이터 홈 cache/models에 두며 기존 Timestamp 프로젝트 ID와 가변 표시 이름을 구분합니다. [의존성 안내](DEPENDENCIES.md) 참고.

<!-- 2026-10-22 app.py 변경 검토: 페이지 가이드 파일에 inpaint_engine_overrides 키가 추가됐을 뿐 저장 위치·구조는 그대로라 이 문서 내용 영향 없음 -->

<!-- 2026-10-28 app.py(분할 조각의 원본 CV 재사용)·dialogue_extractor.py(TG 없는 영역 분할선) 변경 검토: 이 문서 내용 영향 없음 -->

<!-- 2026-10-28 app.py(영역별 번역 메모 API) 변경 검토: 이 문서 내용 영향 없음 -->

<!-- 변경 검토(2026-10-28): 텍스트 영역 크기 조절 가이드 재사용 규칙 추가, 이 문서 내용 영향 없음 -->

<!-- 변경 검토(2026-10-28): 서버 폴더 목록 API(/api/fs/list) 추가, 이 문서 내용 영향 없음 -->

<!-- 변경 검토(2026-10-28): 가로 이미지 나누기 페이지별 지정(split_override) 추가, 이 문서 내용 영향 없음 -->

<!-- 변경 검토(2026-10-29): 준비 화면에서 열기·작업 흔적 기준(자동 분석 제외) 변경, 이 문서 내용 영향 없음 -->

<!-- 변경 검토(2026-10-29): 나무위키 주소 찾기 API(/api/namu-lookup) 추가, 이 문서 내용 영향 없음 -->

<!-- 2026-10-29 review: app.py 번역 후 영역 변경 감지(ocr_stale) 추가, 이 문서 내용에는 영향 없음 -->

<!-- 2026-10-29 review: app.py 페이지 상세 응답에 영역 참조(region_ref) 읽기 projection 추가. 저장 파일·화면 동작 변경 없음, 이 문서 내용 영향 없음 -->

<!-- 2026-10-29 review: app.py·App.jsx·lib.js 글자 입히기 수동값을 영역 참조로 저장·편집(이중 기록). 편집기 사용법·화면 라벨 변경 없음 -->

<!-- 2026-10-29 review: app.py·App.jsx 화자·번역 메모를 영역 참조 키로 저장(구형 키 병행). 편집기 사용법 변경 없음 -->

<!-- 2026-10-29 review: region_refs.py·app.py·render_text_overlay.py Overlay 보관·복원·롤백·구 번들 저장 보완. 이 문서 내용 영향 없음 -->

<!-- 2026-10-29 review: render_text_overlay.py·app.py·App.jsx 렌더러 guidance 파생 참조 일치와 저장 요청 표시. 이 문서 내용 영향 없음 -->

<!-- 2026-10-29 review: app.py·region_refs.py TG digest 보호와 메모 보관 저장 경로. 이 문서 내용 영향 없음 -->

<!-- 변경 검토(2026-10-30): 페이지 가이드 파일에 custom_masks 키가 추가됐을 뿐 저장 위치·구조는 그대로라 이 문서 내용 영향 없음 -->

<!-- 2026-10-29 review: region_refs.py·app.py·render_text_overlay.py TG digest를 원본 TG 기준으로 변경. 이 문서 내용 영향 없음 -->

<!-- 변경 검토(2026-11-10): 린트 정리(미사용 import·변수, 죽은 코드 제거)로 소스가 바뀜. 동작 변화 없음, 이 문서 내용 영향 없음 -->
