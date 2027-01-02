# 코드베이스 파일 맵

> 마지막 확인: 2026-11-28. 현재 구조 트리와 프론트엔드·파이프라인·스크립트 섹션을 실제 모듈 기준으로 갱신했다.
> 표준 진입점은 `app.py`(편집기)와 `run_pipeline.py`(CLI)다.

작성일: 2026-05-05 / 최종 갱신: 2026-11-28

2026-10-20: 근거 검증형 용어집을 작품 메모(인물·말투·고유 용어)와 영역별 화자 지정으로 단순화했다. 흐름은 [WORK_GLOSSARY.md](WORK_GLOSSARY.md) 참고.

영역 용어·호환 모듈 설명 갱신: 2026-10-19. 본문의 처리 분류는 경계 기반/텍스트 기반이며, 파일명·함수명·저장 키의 과거 이름은 호환을 위해 유지한다.

`archive/`, 출력물, 이미지, 가상환경은 제외하고 현재 실행 경로의 소스만 정리했다.

현재 연결 상태와 다음 작업은 [PIPELINE_STATUS.md](PIPELINE_STATUS.md) 참고.
단계별 내부 로직은 [pipeline_guide.html](pipeline_guide.html) 참고.
FloodFill 필터 체계 상세는 [FLOODFILL_MASKING_PROGRESS.md](FLOODFILL_MASKING_PROGRESS.md) 참고.

## 현재 구조

```text
NEW_COMIC_TRANSLATOR/
├── app.py                  # FastAPI 기반 리뷰 UI (현재 메인 UI). 도우미·요청 모델·create_app()
├── routers/                # app.py의 API 라우트 묶음. 묶음마다 build_router(app_module)를 두고 create_app()이 등록
│   ├── sessions.py         # 프로젝트 목록·생성·삭제·메타, 페이지 나누기, 원본 연결, 서버 폴더 탐색, 이미지 가져오기·올리기
│   ├── analysis.py         # 페이지 처리 정책, 분석(Step 1-3)·수동 보정, 화자·R 번역 메모, OCR 재실행 알림
│   ├── glossary.py         # 작품 메모 연결·저장·초안, 나무위키 조회
│   ├── final.py            # OCR·번역 실행(run-final), 글자 입히기 적용, 내보내기, 이미지 생성 결과, /api/file
│   ├── restore.py          # /api/restore/* (AI 글자 지우기·배경 복원)
│   └── system.py           # 서버 상태·재시작, LaMa 작업 프로세스, OCR 모델·글꼴 목록, 사용자 매뉴얼
├── scripts/                # MCP·디버그·배치·마이그레이션·메모리 측정 스크립트
│   ├── run_editor_mcp.py       # UI 독립 stdio MCP 진입점 (조회·검토 초안)
│   ├── configure_editor_mcp.py # 프로젝트 로컬 Codex/Claude MCP 설정 생성
│   ├── run_debug_pipeline.py   # Debug 이미지 일괄 실행 wrapper
│   ├── visualize_debug.py      # Debug bbox 시각화
│   ├── run_page_flow.py        # 단일 페이지 편집기 흐름 일괄 실행(bind→analyze→regions→erase→final)
│   ├── series_batch.py         # 권 단위 일괄 처리(생성→스크리닝→편집기 흐름 처리)
│   ├── series_select.py        # 로컬 분석 기반 AI 처리 대상 페이지 선별
│   ├── series_spend.py         # 프로젝트 누적 지출 추정·예산 한도 점검
│   ├── series_translate.py     # 권 단위 LLM 스크리닝 및 선별 페이지 이미지 통번역
│   ├── sfx_draw.py             # 확인한 목록대로 효과음만 다시 그려 대사 아래층에 얹기(유료). 말풍선으로 잘못 잡혀 지워진 그림은 원본으로 되돌려 보낸다
│   ├── running_title.py        # 쪽마다 되풀이되는 작품 제목을 찾아 한글 그림 하나로 통일
│   ├── site_watermark.py       # 수집 사이트가 찍은 반투명 글자를 걷어 내고 밑그림 복원. 그림자가 있어 색이 여러 가지인 글자는 화소마다 색과 투명도를 구한다.
│   ├── sfx_screen.py           # 그리기 전 효과음 스크리닝 목록(이미지 생성 없음)
│   ├── series_triage.py        # 썸네일 시트 기반 특별 페이지(표지·컬러 등) 저비용 선별
│   ├── cover_title_redraw.py   # 표지 작품명 크롭 단독 이미지 편집 재그리기
│   ├── prepare_workspace.py    # 데이터 홈 기본 폴더·안내 생성
│   ├── migrate_workspace.py    # 로컬 작업 데이터를 데이터 홈으로 APFS 백업 이전
│   ├── migrate_images_to_webp.py # 예전 PNG 중간 이미지를 무손실 WebP로 변환(기본 dry-run)
│   ├── migrate_input_sources.py # 일반 페이지 원본 해시 재연결 마이그레이션
│   ├── probe_lama_shape_memory.py # LaMa(MPS) 입력 크기 변화 메모리 footprint 측정
│   └── probe_step3_memory.py   # Step 3 반복 호출 메모리 증가 측정
├── web/                      # app.py 정적 자산 (index.html, styles.css, app.bundle.js)
├── frontend/                    # web 프론트엔드 소스 + esbuild 빌드 설정
│   ├── package.json
│   └── src/
│       ├── main.jsx            # React 엔트리포인트
│       ├── App.jsx              # 세션/이미지 목록/워크플로우 탭 상태와 화면 조립 (떼어 낼 수 있는 상태는 hooks/로)
│       ├── hooks/               # App.jsx에서 떼어 낸 커스텀 훅 (상태 묶음별, 아래 표 참고)
│       ├── StartScreen.jsx      # 홈: 파일·폴더 불러오기, 최근 프로젝트, 분석 방법
│       ├── ServerFolderPicker.jsx # 홈: 서버 폴더(외장 /Volumes 포함) 둘러보기·선택 창
│       ├── PagePreparation.jsx  # 가로 이미지 나누기: 미리보기 창(시작 화면)과 같은 프로젝트에 적용
│       ├── SourceLinks.jsx      # 원본 폴더 재연결 미리보기·적용 컨트롤
│       ├── ServerStatus.jsx     # 서버 연결·코드 버전 상태등 (재시작·새로고침 필요 표시, 작업 진행률과 별개)
│       ├── ImagePreview.jsx     # 비교 이미지 확대·전체/너비 맞춤 (버전 갱신 시 깜박임 방지), marks로 AI 지움 영역 겹쳐 표시
│       ├── OriginalFocusPane.jsx # 글자 입히기 원본 패널 (선택 박스 확대 연동)
│       ├── GlossaryPanel.jsx    # 프로젝트명 옆 작품 메모: 작품 연결·인물/용어 표 편집·URL 초안
│       ├── SpeakerPicker.jsx    # 기타(9) 화자 검색 선택 대화상자
│       ├── EditorCanvas.jsx      # Step 3 영역 분석 캔버스 (Konva)
│       ├── OverlayCanvas.jsx     # Step 5 텍스트 오버레이 편집 캔버스 (Konva)
│       ├── FloatingPanel.jsx     # 캔버스 위 드래그·접기·선택영역 자동 회피 플로팅 패널
│       ├── DialogueList.jsx      # 글자 입히기 탭 대사 리스트 (원문·번역·검수 상태·필터) 세로 태블릿에서는 스스로 스크롤하지 않고 패널 스크롤을 따른다
│       ├── DialogueDock.jsx      # 데스크톱 상태 줄의 대사 줄과 위로 열리는 가로 목록
│       ├── AiErasePanel.jsx      # AI 글자 지우기: 확인 창 + 진행·후보·적용 카드 (이미지 편집 모델, 영역 모드와 쪽 전체 모드)
│       ├── ImageGenerationPanel.jsx # 이미지 생성 권장 배지·미검토 생성 후보 비교 대화상자
│       ├── PageJump.jsx          # 상단의 [쪽 번호] / 전체 쪽수 입력 이동
│       ├── DialogHost.jsx        # 브라우저 confirm/prompt 대체 앱 내 확인·입력 대화상자 호스트
│       ├── dialogs.js            # askConfirm()/askText() 대화상자 요청 창구
│       ├── GuidanceToolIcon.jsx  # 영역 분석 도구 공통 SVG 선 아이콘
│       ├── canvasLabels.js       # 영역 분석 캔버스 TG/R 번호 겹침 회피 배치 계산
│       ├── regionExclusion.js    # TG/R 제외 미리보기 및 삭제된 수동 가이드 정리
│       ├── keymap.js             # 키보드·마우스 단축키 단일 정의
│       ├── viewportControls.js   # 두 캔버스 공용 확대/이동/맞춤, 터치 제스처 판정
│       ├── touch.js              # 터치 화면 판별, 캔버스 손가락 거르기, Shift·Alt 화면 보조 키
│       ├── redrawFailures.js     # 전체 다시 그리기에서 실패한 쪽 모으기·안내 문장
│       ├── zoomRelease.js        # 글자 입히기에서 캔버스 바깥을 눌렀을 때 선택과 확대를 풀 자리인지 판정
│       ├── quickBarPlace.js      # 고른 박스 옆 빠른 크기 막대·삭제 버튼과 세로쓰기 편집 툴바의 자리 고르기
│       ├── TouchBar.jsx          # 터치 화면 아래 조작 막대(실행 취소·보조 키·붓·쪽 이동·적용)
│       ├── TouchTextSelect.jsx   # 터치 화면의 편집 중 글자 선택·손잡이·잘라내기 메뉴(계산은 touchText.js)
│       ├── OcrBatchPrompt.jsx    # 수동 작업 60%·80% 진행 시 백그라운드 번역을 묻는 알림·진행 표시
│       ├── OcrJobsDrawer.jsx     # 상단 '번역·작업' 드로어: OCR·번역 대기열, 추가 프롬프트, 넓게 보기(4단 보드)
│       ├── TaskProgressModal.jsx # 번역·재번역·AI 통번역·효과음 찾기 실시간 진행 팝업(단계·경과 시간·로그, 백그라운드 숨김)
│       ├── PageCropModal.jsx   # 편집기 내 단일 페이지 여백 자동 감지·드래그 크롭 모달(원본 보존·기존 좌표 보정)
│       ├── ImageGenProgress.jsx  # AI로 통번역(이미지 생성) 진행 창: 모델·경과 시간·진행 메시지, 완료 뒤 결과 보기
│       ├── ShortcutHelp.jsx      # ? 단축키 도움말
│       ├── regionTypes.js        # 경계 기반/텍스트 기반 용어 및 과거 타입 호환
│       ├── prefetchPlan.js       # 다음 페이지 미리 분석 대상 선택(보던 페이지 뒤 5장까지, 설정이 꺼져 있으면 없음)
│       ├── storage.js            # 화면 설정 localStorage 읽기·쓰기(막혀 있어도 기본값)
│       ├── overlayNormalize.js   # 글자 입히기 수동값 정리(크기·굵기·외곽선·안전 영역 범위)
│       ├── overlayHistory.js     # 글자 입히기 편집 기록 쌓기·Undo/Redo 한 칸
│       ├── guidanceHistory.js    # 영역 분석 가이드 편집 기록 목록·항목 빼기
│       ├── ocrStatus.js          # OCR·번역 대기열 페이지 상태·진행률 판정
│       ├── reviewProgress.js     # 확인한 페이지 진행률·번역 알림 기준 계산
│       ├── workspaceResume.js    # 서버 재시작·새로고침 뒤 다시 열 프로젝트 고르기
│       ├── RegionTypeBadge.jsx   # 공통 처리 기준 배지
│       └── lib.js                # 공용 순수 헬퍼 함수 + 상수
├── run_pipeline.py             # CLI 진입점
├── pytest.ini                  # pytest 수집 경로를 tests/로 고정
├── ruff.toml                   # 린트 기준 (ruff check .)
├── .github/workflows/ci.yml    # push·PR마다 린트와 테스트 자동 실행
├── tests/                      # pytest 테스트 (문서 동기화 검사 포함)
├── proof/                      # 검증용 스크립트 및 출력물
│   └── src/                    # 검증 보조 스크립트 (삭제 금지)
├── batch/                      # OpenAI Batch API 보존 영역 (레퍼런스)
│   ├── submit_batch_folder.py
│   ├── receive_batch_result.py
│   └── check_all_batches.py
├── archive/                    # 현재 실행 경로 아님 (retired_gradio_ui/ 등)
└── pipeline/
    ├── pipeline_runner.py      # 5단계 파이프라인 실행 엔진 + stream_subprocess()
    ├── input_preprocessor.py   # 입력 정리 (가로 2페이지 spread 자동 분할)
    ├── page_preparation.py     # UI 입력: 중앙 표지 crop(흰색·회색 등 균일 여백 포함)·우→좌 펼침 계획(page_plan·build_plan)과 같은 프로젝트 안 분할(split_in_place, 원본 보존)
    ├── image_store.py          # 중간 이미지의 이름·저장 형식(무손실 WebP, 예전 PNG 읽기, 하드 링크)을 정하는 한 곳
    ├── project_finish.py       # "작업 완료": 비교·요청 이미지와 미리보기 정리
    ├── page_crop.py            # 편집기 내 단일 페이지 여백 자르기·크롭 엔진(외부 원본 무손상, 기존 작업 JSON·마스크·복원 패치·최종 이미지 좌표/크기 보정)
    ├── page_rebase.py          # AI 통번역 이미지를 새 바탕(입력)으로 놓아 다시 편집하게 하고, 이전 상태를 보관·복원
    ├── page_renumber.py        # 프로젝트 내 페이지 파일명과 연관 작업 산출물을 5자리 순번(00001…)으로 원자적 일괄 리네이밍(외부 원본 무손상·고아 파일 격리)
    ├── cloud_vision_api.py     # Step 1
    ├── text_group_builder_v2.py  # Step 2
    ├── dialogue_extractor.py   # Step 3 진입점 (경계 기반 검출 + 텍스트 기반 지우기 + OCR sheet)
    ├── reading_order.py        # R 번호 읽기 순서: y 분포 층 → 층 안 칸 여백 XY-cut(나란한 세로 칸은 층 합침) → 칸 안은 오른쪽→왼쪽
    ├── bubble_detector.py      # 말풍선 FloodFill 검출 코어 (구 floodfill_anchor_probe.py)
    ├── flood_split.py          # shared flood region split 후보 평가
    ├── text_group_lines.py     # 겹친 글자 묶음의 줄 정리, 따로 놓인 대사 판정(간격·읽는 순서)
    ├── white_bubble_rescue.py  # 텍스트 기반으로 넘어가기 직전, 흰 말풍선인지 모양으로 재확인
    ├── edge_barrier_flood_rescue.py  # 열린 말풍선 edge barrier 구제
    ├── bubble_text_filters.py  # 말풍선 후보 텍스트 필터 정책
    ├── unboxed_text_detector.py  # 텍스트 기반 후보 local mask 검증
    ├── unboxed_grouping.py     # 텍스트 기반 처리 대상 TG 선별·인접 TG 묶기
    ├── text_style_metrics.py   # TextFragment 기준 글꼴 스타일 지표
    ├── run_masked_vis.py       # 텍스트 기반 추출·통합 마스킹 시각화 (dialogue_extractor가 import)
    ├── bubble_candidate_visualizer.py  # 말풍선 후보 검토 시각화 (*_bubble_vis.jpg)
    ├── manual_guidance.py      # 편집기 guidance → 유효 TG 생성, atomic JSON 쓰기
    ├── region_types.py         # 처리 기준 상수·기존 JSON 타입 호환·비파괴 projection
    ├── editor_review_bridge.py # 세션 산출물 조회·이미지 crop·revision·미적용 검토 초안
    ├── image_generation_bridge.py # 이미지 생성 권장·요청·결과 등록과 최종 출력 적용 브리지
    ├── paths.py                # 데이터 홈(`~/ComicTranslator`, `COMIC_TRANSLATOR_HOME`) 경로 정의
    ├── project_paths.py        # 프로젝트 JSON 상대 경로 저장·실행 시 절대 경로 해석
    ├── source_library.py       # 원본 폴더 직접 참조 및 호스트별 해시 재연결
    ├── running_pages.py        # 처리 중인 페이지 기록(중복 실행 방지·중단)과 다시 번역 전 결과 보관
    ├── geometry.py             # 사각형 좌표 유틸
    ├── gemini_ocr_translate_v5.py  # Step 4 (GPT-6.1 Terra 기본, OpenAI Responses API · Gemini generate_content 선택)
    ├── openai_tasks.py        # OpenAI 작업별 Terra/Sol/Luna 라우팅·JSON 출력·제한 승격
    ├── work_glossary.py        # 작품 메모 저장·이전 형식 이관·URL 초안(OpenAI 1회)·번역 참고문·region 화자 프롬프트
    ├── work_sources.py         # 공개 작품 URL의 제한 수집·본문 추출
    ├── font_style_analyzer.py  # Step 4 직후 render_hint CV 보정
    ├── source_font_match.py    # 원본 일본어 서체·굵기(고딕은 두 단계) 판정과 글자 크기 측정(기준 글꼴과 모양 비교, AI 없음)과 종류별 자동 스타일
    ├── render_text_overlay.py  # Step 5
    ├── text_spans.py        # Step 5 보조: 한 박스 안 부분 스타일(text_spans) 해석과 줄 간격 계산(순수 함수)
    ├── font_candidates.py   # 편집기 글꼴 후보 창: 후보 글꼴 목록·고르기·비교 그림 렌더(파일 저장·AI 없음)
    ├── source_font_size.py  # Step 5 보조: 원본 글자 크기 → 번역문 글자 크기 상한
    ├── overlay_anchor.py       # 영역 사각형 겹침(IoU) 계산과 구형 위치 재매칭(서버는 단계 6부터 region_refs.py를 쓴다)
    ├── region_refs.py          # 영역 참조(region_ref) 해석기: 번역·수동값·화자·메모를 R 번호 대신 TG 집합으로 연결 (순수 함수)
    ├── logging_setup.py        # 진입점용 로깅 설정(서버는 수준·모듈 표시, 단계 스크립트는 메시지만)
    ├── live_text.py            # 글 편집 중인 박스 하나를 최종 렌더러로 그리는 상주 프로세스(파일 저장·AI 없음)
    ├── lama_worker.py          # 상주 서버용 LaMa 작업 프로세스(프로젝트 홈 이동·1시간 유휴 시 종료해 메모리 반환)
    ├── background_restore.py   # 배경 복원 엔진 (문맥 영역·마스크 분리, LaMa, 확정 패치 합성). 편집기 탭은 제거됐고 AI 글자 지우기가 쓴다
    ├── ai_text_erase.py        # 이미지 편집 모델로 페이지 글자 지우기 (16배수 덧대기·잘라내기, gemini-*는 gemini_image로)
    ├── ai_erase_region.py      # AI 지우기 영역 모드의 순수 계산(크롭 사각형·합성 마스크·사라진 영역 패치 판정, 효과음 다시 그리기 프롬프트)
    ├── final_edits.py          # AI 통번역 이미지에서 지정한 곳만 다시 그린 조각을 최종 출력에 얹고 되돌리기(바탕 이미지 보관)
    ├── sfx_lexicon.json        # 작품 공통 효과음 어휘집(확정한 번역만). 대응표 후보의 맨 앞에 합쳐진다
    ├── sfx_suggest.py          # 효과음 다시 그리기의 한국어 의성어 후보: 일본어 효과음 대응표(PRESETS) + 효과음·장면 크롭을 본 모델 제안(배치 지시 포함)
    ├── codex_image.py          # Codex CLI(ChatGPT 요금제)의 내장 이미지 생성으로 크롭 편집. `codex exec` 하위 프로세스, 비율 확인 뒤 원래 크기로
    ├── sfx_locator.py          # 효과음 찾기: CV가 못 잡는 효과음의 위치(읽기·대략 박스)를 비전 모델에게 묻는 후보 계산
    ├── image_routes.py         # 프로젝트 설정의 이미지 AI 경로(통번역·지우개·다시 그리기별 Vertex/Gemini API/OpenAI/Codex) 목록·저장 규칙·연결 확인
    ├── gemini_image.py         # Gemini 이미지 모델(Nano Banana 3) 편집. 비율 프리셋 덧대기·축소·잘라내기
    ├── openai_image_redraw.py  # 렌더 생략 페이지 이미지 재생성 (app export, OpenAI·Gemini 분기)
    ├── vis/                    # pipeline 진단 시각화 도구
    ├── experimental/           # pipeline 승격 후보 실험 모듈 (`inpaint_candidate.py`, `clone_stamp.py`)
    ├── ocr_reference/          # 글꼴 스타일 참고 이미지
    ├── archive/                # 폐기 모듈 보관 (floodfill_anchor_probe.py, apply_masking.py 등)
    └── __init__.py
```

## 표준 파이프라인

```text
입력 이미지 (CLI는 input_preprocessor로 가로 2페이지 spread를 자동 분할)
  ↓
Step 1: Cloud Vision API (이미지 단위 호출, upscale2x_clahe 전처리, languageHints=["ja","en"])
  → {work_dir}/json/{name}_cv.json
  ↓
Step 2: Text Grouping (text_group_builder_v2)
  → {work_dir}/json/{name}_text_groups.json
  ↓
Step 3: 대사 추출 (dialogue_extractor — 경계 기반 검출 + 텍스트 기반 지우기 + OCR sheet)
  → {work_dir}/json/{name}_regions.json
  → {work_dir}/masked/{name}_masked.jpg
  → {work_dir}/sheets/{name}_indexed_sheet.jpg
  → {work_dir}/vis/{name}_bubble_vis.jpg
  ↓
Step 4: OCR + 번역 + integrated JSON 생성 (gemini_ocr_translate_v5)
  → {work_dir}/json/{name}_integrated.json
  ↓
Step 5: Text Overlay (regions.json으로 bbox·safe rect 결정)
  → {output_dir}/final/{name}_final.jpg
```

각 단계는 별도 subprocess로 실행되며, 어느 단계든 실패하면 그 이미지는 실패로 끝난다. 예전 Step 5 White Masking(`apply_masking.py`)은 없어졌고 마스킹은 Step 3이 직접 만든다.

예전 `integrate_ocr_v3.py` 단계는 메인 파이프라인에서 제거됐다. 현재는 `pipeline/gemini_ocr_translate_v5.py`가 LLM 응답을 바로 overlay가 읽는 integrated JSON 구조로 저장한다.

## Root Wrapper

### `main.py`, `run_test_pipeline.py` — 폐기됨

Gradio UI(`main.py`)와 test_image 범위 실행 wrapper(`run_test_pipeline.py`)는 2026-08-14에 `archive/retired_gradio_ui/`로 옮겼다. UI는 `app.py`, CLI는 `run_pipeline.py`를 쓴다. `main.py` 전용이던 `difficulty_scorer.py`, `gemini_image_redraw.py`도 함께 `pipeline/archive/`로 옮겼다.

### `app.py` (현재 메인 UI)

FastAPI 기반 로컬 리뷰 웹앱이다. TG(Anchor Text Group) 수동 보정, Step 3 flood region 재판정, OCR/번역, 텍스트 오버레이 배치까지 한 화면에서 다루는 캔버스 편집기를 제공한다.

**모듈 구성** — `app.py`에는 세션·캐시·분석·렌더 도우미, 요청 모델, `create_app()`이 있고, API 라우트는 묶음별로 `routers/`에 있다. `create_app()`은 앱 생성, LaMa 작업 프로세스 연결, 라우터 등록, 정적 파일(`/fonts`, `/`) 마운트만 한다. 각 라우터 모듈의 `build_router(app_module)`은 `create_app()`이 넘긴 `app.py` 모듈 객체를 받아, 처리기 안에서 `app_module.X`로 도우미·상수를 호출 시점에 찾는다. 두 가지 이유가 있다. 시험이 `monkeypatch.setattr(app, "X", ...)`로 바꾼 값을 처리기가 그대로 봐야 하고, `python app.py`로 띄우면 모듈 이름이 `__main__`이라 라우터가 `import app`을 하면 `app.py`가 한 번 더 실행돼 작업 표(`_RESTORE_JOBS`)·캐시·잠금이 둘로 갈린다. 그래서 `routers/`의 모듈은 `app`을 import하지 않는다. 라우트는 묶음 순서로 등록되며, 같은 메서드에서 서로의 경로를 가로채는 라우트가 없어 순서가 매칭에 영향을 주지 않는다(`tests/test_app_routers.py`가 이 조건과 스크립트 실행 시 전역 공유를 확인한다). 라우터만 쓰는 import는 `app.py`에 `# noqa: F401`로 남겨 `app.X`로 바꿔 끼울 수 있게 했다.

```bash
python3 app.py            # http://127.0.0.1:7870
python3 app.py --no-browser --port 7870
```

**세션 구조** — 이미지를 불러오면 `~/ComicTranslator/projects/{session_id}/`에 `input/`, `work/`, `output/` 하위 폴더가 생기고, `project.json`이 이미지 목록·guidance·프로젝트명을 기록한다. 폴더와 `project.json`을 새로 만드는 것은 `ensure_session()`이고 새로 만들기(`POST /api/sessions/new`)·올리기·서버 폴더 가져오기만 쓴다. 그 밖의 조회·수정은 `load_session()`을 써서, 없는 프로젝트 ID면 아무것도 만들지 않고 404를 준다(분석·번역 스트림은 오류 이벤트). 화면은 기억해 둔 프로젝트가 404이면 기억을 지우고 안내와 함께 홈으로 간다.

**캐시 구조** — 이미지 `sha256` 해시를 키로 3단계 캐시를 둔다. 같은 이미지를 여러 세션에서 다시 불러와도 재계산하지 않는다.

| 캐시 | 위치 | 대상 |
| --- | --- | --- |
| 입력 캐시 | `~/ComicTranslator/cache/input/` | 원본 이미지 파일 (심볼릭 링크로 세션에 연결) |
| CV 캐시 | `~/ComicTranslator/cache/cv/` | Step 1 Cloud Vision 결과 (`*_cv.json`). 가로 이미지를 나눈 조각은 자기 캐시가 없으면 분할 전 원본 캐시를 `crop_rect`로 잘라 쓴다(`app.py` `hydrate_cv_cache`·`crop_parent_cv_rows`) |
| 분석 캐시 | `~/ComicTranslator/cache/analysis/` | Step 3까지 결과 (`text_groups`, `regions`, `indexed_sheet`, `masked`, `bubble_vis`) + manual guidance 결과 |

guidance(수동 보정)가 있는 이미지는 `guidance_digest`(guidance 내용의 sha256)로 별도 하위 캐시를 둬서, 같은 guidance 조합이면 Step 3 재실행 없이 그대로 재사용한다.

**주요 API 엔드포인트**

| 엔드포인트 | 역할 |
| --- | --- |
| `GET /api/session/{id}` | 세션 메타 + 페이지 **요약** 목록(URL, 상태 플래그, `detail_rev`)과 `hydration_pending`. 정상 상태에서는 파일을 쓰지 않는다 |
| `GET /api/session/{id}/page/{image_id}` | 선택한 페이지 하나의 전체 레코드(`regions`, `integrated`, `text_groups`, guidance 등). 읽기 전용 |
| `POST /api/import-path`, `/api/upload` | 이미지 폴더/파일을 세션에 추가 |
| `POST /api/pages/override` | 가로 이미지 나누기 페이지별 지정(`split_override`: 가로 그대로·분할선 x) 저장 |
| `GET /api/fs/list` | 서버 폴더 선택 창용: 하위 폴더 이름, 현재 폴더 이미지 수, 홈·외장 볼륨 바로가기 |
| `POST /api/analyze(-stream)` | Step 1~3 실행 (pre_ocr까지), 캐시 우선 재사용. `POST /api/analyze`는 `stop_after="text_groups"`를 받으면 Step 1~2(CV·글자 묶음)까지만 하고 분석 캐시에는 저장하지 않는다(`-stream`은 미지원) |
| `POST /api/guidance`, `/api/guidance/clear` | 수동 보정(TG 삭제/split, edge barrier, manual region 등) 반영 후 Step 3 재실행 |
| `POST /api/run-final(-stream)` | Step 4(OCR/번역) + Step 5(오버레이) 실행. body의 `ocr_model`로 모델 지정. `image_id`는 페이지 ID·`all`·`failed`·`batch`(`image_ids`로 지정한 페이지만, 이미 번역된 페이지는 건너뜀) |
| `GET /api/ocr-models` | OCR/번역 모델 목록(`id`, `label`, `note`)과 기본값 |
| `GET /api/glossary/{session_id}`, `POST /api/glossary/bind`, `/api/glossary/unbind`, `/api/glossary/save`, `/api/glossary/draft` | 작품 메모 연결·저장·URL 초안. 메모 참고문을 Step 4 프롬프트에 붙인다 |
| `GET /api/namu-lookup` | 작품명으로 나무위키 문서 주소 찾기(`pipeline/work_sources.py`의 `namu_lookup`, 이동 주소만 읽음) |
| `POST /api/session/ocr-model` | 프로젝트의 OCR·번역 모델(LLM 경로)을 `project.json`의 `ocr_model`에 저장한다(빈 값이면 기본 모델). 요청에 모델이 없으면 번역(`run_final_for_item`)과 AI 글자 지우기가 이 값을 쓰고, 최근 프로젝트 목록에도 `ocr_model`이 나간다. 화면은 프로젝트를 열 때 이 값을 쓰고, 예전에 브라우저에만 저장한 값은 한 번 서버로 옮긴다. 상단 배지(`llm-route-badge`, 선택 상자라 언제든 바꿀 수 있고 이미 번역된 페이지는 그대로 둔다)와 최근 프로젝트 카드(번역 경로)에 표시한다 |
| `POST /api/server/restart` | 같은 명령으로 서버 프로세스를 다시 띄운다. 진행 중 작업이 있으면 409, `?force=true`면 중단하고 재시작 |
| `POST /api/lama/release` | 프로젝트 홈으로 나갈 때 화면이 부른다. 다른 작업이 없으면 LaMa 작업 프로세스를 끝내 메모리를 돌려주고, 있으면 그대로 둔다(`released`, `busy`, `status`) |
| `GET /api/lama/status` | LaMa 작업 프로세스 상태(`running`, `pid`, `idle_sec`, `uptime_sec`, `idle_release_sec`) |
| `GET /api/health` | 연결 확인. `stale_code`(서버 시작 뒤 바뀐 Python 파일)와 `bundle`(화면 번들 버전)을 함께 돌려준다 |
| `POST /api/region-context` | R별 번역 메모 저장(`context_by_region`, 영역 키). 다음 OCR/번역 때 영역별 번역 가이드로 붙는다 |
| `GET /api/speakers/{session_id}/{image_id}`, `POST /api/speakers` | 페이지별 R→화자 지정(`work/speakers/{image_id}.json`의 by_region, 기존 by_tg 호환). Step 4가 R 화자 목록을 프롬프트에 붙인다 |
| `POST /api/overlay/apply` | 오버레이 위치/폰트만 다시 렌더링 (OCR 재실행 없음). 수동값을 영역 참조(`regions_by_ref`)와 구형 번호 키(`regions`)로 함께 저장(`store_overlay_guidance`) |
| `GET /api/session/{id}/export`, `POST /api/export/generate-missing` | 결과 ZIP 내보내기, 실패 이미지 OpenAI 이미지 생성 fallback |
| `GET·POST /api/session/{id}/finish` | 작업 완료. GET은 지울 파일 수와 줄어들 용량만 계산하고, POST가 비교·요청 이미지와 미리보기를 지운다(`pipeline/project_finish.py`). 번역·AI 작업이 진행 중이거나 프로젝트를 연 직후 저장된 편집을 다시 적용하는 중이면 409. `/running`의 `restore_jobs`·`hydrating`으로도 알 수 있다 |
| `GET /api/restore/preview` | 작업 완료로 지운 복원 미리보기를 다시 만들어 보여 준다. 파일이 있으면 화면은 `/api/file`을 쓴다 |
| `GET /api/file` | 세션·입력 캐시·분석 캐시 폴더 아래 이미지 파일 서빙 |
| `/api/restore/*` | 배경 복원 엔진 API: 상태·자동 마스크·마스크 저장·LaMa 작업 실행/조회·확정·패치 제거. 배경 복원 탭이 제거돼 현재 화면에서는 `ai-erase`·`info`·`job`·`accept`·`patch/remove`만 쓴다 (`pipeline/background_restore.py`) |
| `POST /api/sfx/locate` | 영역 분석 탭 `⋯` 메뉴의 `효과음 찾기`(요청할 때만). 쪽 이미지를 줄여 프로젝트 OCR·번역 경로의 비전 모델에 직접 보내 효과음의 읽기와 대략의 박스를 받는다. CV·TG를 거치지 않는다. 이미 영역인 곳은 빼고 박스를 사방으로 넓힌 후보만 돌려주며 영역은 만들지 않는다. 화면이 후보를 가이드의 텍스트 기반 영역(`manual_ubox_guide`)으로 추가하고 `변경사항 적용`에서 영역이 만들어진다 (`pipeline/sfx_locator.py`, `routers/analysis.py`) |
| `POST /api/restore/ai-erase` | 원본 페이지를 이미지 편집 모델로 보내 글자를 지운 후보를 만드는 작업. 조회·확정·제거는 위 `/api/restore/job`·`accept`·`patch/remove`를 그대로 쓴다. 확정하면 페이지 전체 패치(engine `ai-erase`). 요청의 `ocr_model`이 `gemini-*`이면 Gemini 이미지 모델로 지운다(`vertex:` 모델은 OpenAI 이미지로 간다). `region_id`를 주면 그 영역 크롭만 보내 그 영역만 지우는 영역 모드(`pipeline/ai_erase_region.py`). 쪽 전체 모드는 `scope`로 범위를 고른다: `regions`는 영역(R) 안의 글자 획 주변만 합성해 영역 밖 효과음은 원본을 유지하고(`all_regions_patch_mask`), `page`는 쪽 전체를 바꾼다. 찾은 효과음 박스는 박스 안의 굵은 획 둘레만 합성한다(`sfx_stroke_mask`: 열기 7px로 점 톤의 점을 지워 굵은 획만 남기고, 획 끝의 가는 부분을 되살린 뒤 33px 넓힘. 컷 테두리처럼 박스 폭 전체를 가로지르는 가는 덩어리는 뺌. 열기를 9px로 하면 얇은 가로획이 떨어져 나가 실측으로 7px을 골랐다). 박스 전체를 바꾸면 모델이 다시 그린 점 톤 무늬가 사각형으로 달라 보이기 때문이며, 굵은 획을 못 찾으면 박스 전체를 쓴다. `scope=regions`에 `include_sfx=true`를 더하면(화면의 `대화 영역 + 효과음`, 기본 선택) 같은 작업 안에서 먼저 효과음 위치를 찾아(`pipeline/sfx_locator.py`) 그 박스 사각형 전체까지 합성 마스크에 넣고, 찾은 박스를 작업 메타 `sfx_items`로 돌려준다. 쪽 전체 기본 프롬프트(`ERASE_PROMPT`)는 대사·설명글만 지우라고 해서 모델이 큰 효과음을 그림으로 보고 남기므로, 효과음을 찾았으면 위치(쪽 대비 %)와 읽기를 담은 지시를 프롬프트에 덧붙인다(`sfx_erase_prompt`). 위치 찾기가 실패해도 대화 영역 지우기는 진행하고 `sfx_error`만 남긴다. 화면은 적용할 때 `sfx_items`를 텍스트 기반 영역 후보로 가이드에 추가한다. quality를 비우면 gpt-image는 medium, Gemini는 low(1K) (`pipeline/ai_text_erase.py`). `mode=redraw`(영역 모드 전용)는 효과음을 같은 화풍의 한국어로 다시 그리고 영역을 좌우 15% 넓힌 사각형 전체를 합성한다. 그릴 글은 `redraw_text`, 비우면 글자 입히기에서 고친 글, 그다음 번역문, 둘 다 없으면 모델이 옮긴다. `redraw_layout`(배치 지시)은 프롬프트에 덧붙인다. 여러 영역(`extra_region_ids`)을 고르면 한 효과음으로 보고 함께 다시 그린다. `engine`(`openai`·`vertex`·`codex`)으로 이미지 경로를 고르고, 비우면 지우기는 Codex(실패하면 세션 API 모델), 다시 그리기는 Vertex NB3 2K(실패하면 Codex)로 보낸다(대체 경로를 쓰면 작업 메타 `fallback`) |
| `GET /api/sfx/presets` | 효과음 대응표 전체(`pipeline/sfx_suggest.py`의 `PRESETS`). 효과음 다시 그리기 확인 창의 참조용 대응표(`frontend/src/SfxReferencePanel.jsx`)가 쓴다. 번역·다시 그리기에 자동으로 넣지 않는다 |
| `POST /api/restore/ai-erase/sfx-suggest` | 효과음 다시 그리기의 의성어 후보. 영역(여러 개면 합집합) 크롭과 둘레 장면을 번역 모델에 보내 읽기·뜻·후보(한국어, 이유, 배치 지시)를 받고, 대응표 후보(`presets`)를 함께 돌려준다. 모델이 실패하면 대응표만 돌려주고 `error`를 남긴다(`pipeline/sfx_suggest.py`). 대응표 후보는 비용 추정(`/api/restore/ai-erase/estimate`, `mode=redraw`) 응답에도 실린다 |
| `GET /manual` | 사용자 매뉴얼 `docs/editor_manual.html`을 그대로 제공. 시작 화면과 `?` 도움말에서 링크 |

**동작 메모**

- 세션 목록 GET은 캐시 연결(hydrate)을 멱등으로 한다. 이미 같은 캐시 파일에 연결돼 있으면 아무것도 쓰지 않는다. guidance 재적용(Step 3 재실행)이 필요한 페이지는 GET에서 돌리지 않고 백그라운드 hydration으로 넘기며, 끝날 때까지 `hydration_pending`이 true다. 프론트는 이 값이 true인 동안만 요약 목록을 다시 받고, 선택 페이지 상세는 `detail_rev`가 바뀔 때만 다시 받는다.
- `/api/file`은 `SESSION_ROOT`, `INPUT_CACHE_DIR`, `ANALYSIS_CACHE_DIR` 아래의 이미지 확장자 파일만 내려준다. 그 밖의 경로는 403이다. 예전처럼 저장소 루트 전체를 열면 `.env`나 인증서 파일까지 읽힌다.
- UI 정적 자산(`web/`)은 `Cache-Control: no-cache`로 내려준다(`RevalidatingStaticFiles`). `index.html`이 버전 없는 `/app.bundle.js`를 참조하므로, 번들을 다시 빌드하면 새로고침만으로 반영된다.
- 업로드·폴더 import는 `allocate_input_path()`로 세션 `input/`에서 이미지 id(stem)와 파일이 모두 겹치지 않는 이름을 고른다. input 파일은 전역 입력 캐시를 가리키는 symlink라서, 기존 경로에 덮어쓰면 다른 이미지(다른 세션 포함)의 원본이 바뀌기 때문이다. `/api/upload`는 `"xb"` 모드로 써서 기존 파일을 따라가 덮어쓰지 않는다.
- `/api/analyze-stream`은 한 장이 실패해도 나머지를 끝까지 처리한다. 실패한 이미지는 `image_id`가 붙은 `error` 이벤트로 알리고, 마지막 `complete` 이벤트를 `ok: false`로 보낸다.
- subprocess 실행(`run_subprocess`, `run_subprocess_stream`)은 `pipeline_runner.stream_subprocess()`를 공유한다. 아래 `pipeline_runner.py` 항목 참고.
- 글자 입히기 수동값(`overlay_guidance.json`, 2026-10-29 영역 참조 전환 단계 6): 키가 R 번호가 아니라 영역 참조다(`"tg:3"`, 세그먼트는 `"tg:3#2"`). 파일은 신형 `regions_by_ref`와 구 코드용 `regions`(현재 integrated 번호 키)·`legacy_digest`·`key_scheme`을 함께 담는다(이중 기록, 롤백 가능). 롤백 기간에 구 코드가 `regions`만 고치면 `legacy_digest`가 달라져 다음 읽기에서 구형이 이긴다. 저장은 `app.py`의 `store_overlay_guidance`(편집기 저장, 구버전 번들의 번호 키 요청도 영역 참조로 변환, `replace`여도 참조 값을 지우지 않음), OCR 직전·직후와 Step 3 재실행 뒤에는 `sync_overlay_guidance_for_record`가 호출된다. 합쳐지거나 갈라지거나 사라진 영역의 값은 `POLICY` 표대로 옮기거나 `unmatched_regions`에 보관한다. 보관된 값은 원래 참조가 다시 현재 영역과 정확히 일치하고 자리가 비어 있으면 재분석 때 되돌아온다(`_migrated: restored`). 재번역으로 사라진 세그먼트(`#k`) 값만 보관되고, 롤백 중 구 코드가 `regions`를 고치면 구형이 이기되 구형으로 표현 못 한 값은 보관한다. 번역 없는 영역의 직접 입력은 구형에서 현재 R 번호 키를 쓰되 번역 번호 키와 겹치면 구형에는 쓰지 않으며(참조 값은 유지), 구 번들의 `replace` 저장도 이런 참조 전용 값을 지우지 않는다. 새 번들은 저장 요청에 `key_scheme: "region_ref_v1"`을 달아 보내며, 이 표시가 있으면 빈 `regions`로 replace해도 모두 지운다(표시 없는 요청이 구 번들). 렌더러는 `regions.json` 옆의 `*_manual_guidance.json`(또는 `manual_guidance_path`)으로 구 파일 수동 영역의 가이드 id를 파생해 앱 projection과 같은 참조를 쓴다. 앱의 저장·동기화(`store_overlay_guidance`·`sync_overlay_guidance_for_record`)와 렌더러(`build_ref_context`)는 원본 TG(`*_text_groups.json`, CV/Step 2 산출)의 `tg_digest`(`raw:` 접두사)를 snapshot(`_anchor.tg_digest`)에 남긴다. TG 끄기·분할은 effective 목록만 바꾸므로 digest가 변하지 않아 shrink/merge/split 해석이 그대로 동작하고, 원본 TG가 새로 매겨져 digest가 달라졌으면(TG 재부여) 참조 문자열이 같아도 위치(IoU 0.6)로만 찾으며 못 찾으면 보관한다. `raw:` 접두사가 없는 예전(effective 기준) digest는 비교하지 않으며, 그것 때문에 `tg_digest_changed`로 보관된 값은 축소·합침 관계로도 되돌아온다. digest가 없는 예전 보관분은 지금 digest를 알 때 위치(IoU 0.5)가 맞을 때만 되돌린다. 화자·번역 메모 저장 API는 합침 보관분(`unmatched_context_by_region_ref`)을 파일에 보존한다. overlay가 `regions.json`보다 나중에 저장된 번호 키가 번역 없는 현재 영역을 가리키면 현재 R 번호로 해석한다. 번역을 다시 한 뒤 번호가 달라져도 값은 번호가 아니라 TG 집합을 따라간다. 이 작업으로 기존 `overlay_anchor.py`의 IoU 재매칭(`stamp_overlay_anchors`·`remap_overlay_guidance`)은 서버가 더는 부르지 않으며, 같은 파일의 `rect_iou`만 해석기가 쓴다.
- 영역 참조(`region_ref`, 2026-10-29 도입 중): 번호 대신 영역이 가진 TG 집합(`tg:10,13`)으로 번역·수동값·화자·메모를 영역에 붙이는 해석기가 `pipeline/region_refs.py`다. `region_instance_ref`(`<origin>|<region_ref>`)는 영역 제외·LaMa 고정처럼 특정 처리 인스턴스에만 걸리는 기록용이다. 짝을 못 찾으면 다른 번호로 옮기지 않고 보관한다. 합침·분할·축소 처리 정책은 `POLICY` 표 한 곳에 모았다. 단위 테스트는 `tests/test_region_refs.py`. 단계 3(읽기 projection)부터 `app.py`의 페이지 상세 응답(`image_record`, `include_detail=True`)이 `project_page()`로 `regions[].region_ref`·`region_instance_ref`·`region_origin`, `integrated.clusters[].source_region_ref`(번역 시점 TG 집합에서 파생)·`resolved_region_ref`(현재 영역 기준), `overlay_guidance_v1`(현재 영역 기준으로 재조정한 `regions_by_ref`)과 `region_ref_report`를 메모리로만 붙인다. 영역 제외·LaMa 고정(`suppressed_regions`·`inpaint_engine_overrides`)은 단계 8부터 새 기록에 `instance_ref`(= `region_instance_ref`, 자동이면 `auto|tg:6`, 수동이면 `<가이드 id>|tg:6`)를 함께 적고, Step 3(`_suppression_matches_region`, `_forced_engine_for_crop`)은 정확히 비교되는 `instance_ref`가 있으면 그것으로만, 없거나 약한(geo·충돌 접미사) 기록은 기존 `target_key`·번호 규칙으로 판단한다. 같은 TG의 자동 영역을 제외해도 새로 그린 수동 영역에는 걸리지 않는다. 이미 저장된 제외·고정 기록은 옮겨 붙이지 않는다. 분석 탭 선택(`selectedGuidanceRegionId`)은 재분석 뒤 같은 `region_ref`를 따라가며 없으면 선택을 푼다. `font_style_analyzer.update_integrated_render_hints`는 `source_region_id`를 현재 번호로 덮어쓰지 않는다. MCP `view_region`·`Observation`·`CandidateAction`에는 선택 인자 `region_ref`가 있다(`region_id`는 그대로). 화자·번역 메모는 단계 7부터 `by_region_ref`·`context_by_region_ref`(영역 참조 키)로 저장·조회하며 `/api/speakers`·`/api/region-context`가 `region_ref`를 받는다(구형 `region_id`+`region_key` 요청도 수용). 프런트 글자 입히기 탭은 단계 6부터 `overlay_guidance_v1.regions_by_ref`를 상태로 쓰고 수동값·선택 키를 `overlay_ref_key`(예 `tg:3#2`)로 잡는다(`lib.js`의 `overlayControlItems`·`regionCluster`·`overlayLayoutEntry`, 화면 라벨은 현재 `region_id`로 `R{n}`/`R{n}-{seg}`). 단계 5부터 `render_text_overlay.py`는 `regions.json`이 있으면(`build_ref_context`) 번역 조각과 수동값을 번호가 아니라 현재 영역의 `region_ref`에 붙인다. 수동값은 `normalize_overlay_guidance`→`reconcile_overlay_guidance`를 거친 `regions_by_ref`만 읽고(번호·`s:`·anchor fallback 없음), 번역이 없는 현재 영역의 복원(`restore_untranslated_regions`)·빈 `text_override` 억제·번역 없는 영역에 직접 입력한 글자(synthetic)도 참조로 판단한다. TG가 현재 어느 영역에도 없어진 번역 조각(TG 비활성화·영역 제외)은 그리지 않는다(`RENDER_VANISHED_GROUP_CLUSTERS`). `overlay_layout.json` 항목은 `region_ref`·`overlay_ref_key`가 추가되고 `region_id`는 현재 R 번호(표시용)가 된다. dict 키는 이중 기록 기간 동안 번역 번호 키(`"5"`, `"7:1"`)를 유지한다. `regions.json`이 없으면 예전 번호 경로로 동작한다. 단계 4부터 새로 쓰는 파일에도 덧붙인다: Step 3 `regions.json`의 각 영역에 `region_ref`·`region_instance_ref`·`region_origin`(자동이면 `auto`, 수동 가이드로 만든 영역이면 가이드 id; 가이드 id를 모르는 구 파일은 guidance(`manual_regions`·`manual_seed_points`·`virtual_walls`)에서 id를 파생하고, 파생에 실패하면 `method:<방법>`이며 이는 약한 참조라 제외·고정 판정에서 구형 키로 내려간다)·`split_parent_anchor_ids`(분할 자식)·`region_ref_weak`/`region_ref_collision`(해당 시), Step 4 `integrated.json`의 cluster마다 `source_region_ref`와 최상위 `region_ref_scheme`·`missing_region_refs`. `region_id`, `source_region_id`, `sentence_id`, 좌표 키는 그대로이며 번역 프롬프트·시트 라벨의 R 번호도 바뀌지 않는다. 가이드 id는 편집기 가이드의 `id`(수동 bubble·seed·ubox)와 Edge 벽의 `box_id`를 `dialogue_extractor.py`가 영역까지 전달한다.
- JSON 저장은 `manual_guidance.write_json()`을 쓴다. 임시 파일에 다 쓴 뒤 `os.replace`로 교체하므로 쓰는 도중 중단돼도 기존 JSON이 잘린 채 남지 않는다.
- Step 4 모델은 편집기 OCR 탭의 선택 상자에서 고른다. 서버 기본값과 같으면 프론트가 `ocr_model: null`을 보내 `--model` 인자를 생략한다. 추가 프롬프트는 `--extra-prompt=값` 형식으로 넘겨 `-`로 시작하는 프롬프트도 옵션으로 오인되지 않는다.

**프론트엔드** — `web/index.html`이 로드하는 `web/app.bundle.js`는 `frontend/src/`를 esbuild로 번들링한 결과물이다. 소스는 다음처럼 나뉜다.

영역 ID는 R 번호로 통일하고 경계 기반/텍스트 기반 배지를 붙인다. 저장된 `bubble/unboxed`를 유지하는 호환 정책과 변수명 변경 내역은 [변경 기록](REGION_PROCESSING_BASIS_CHANGELOG.md)을 참고한다.

| 파일 | 역할 |
| --- | --- |
| `frontend/src/lib.js` | `api()`/`apiStream()` fetch 헬퍼, TG·region·guidance·overlay 관련 순수 함수와 상수, 세션별 OCR 설정(추가 프롬프트·모델) localStorage 저장 |
| `frontend/src/regionTypes.js` | `regionProcessingBasis()`로 과거 타입을 경계 기반/텍스트 기반으로 해석. `regionTypeLabel()`은 배지 이름, `usesEdgeBarrier()`는 검출 방법에 따른 색상 구분 |
| `frontend/src/RegionTypeBadge.jsx` | 공통 R 번호 옆에 표시하는 처리 기준 배지. 미확인 값은 미분류로 표시 |
| `frontend/src/EditorCanvas.jsx` | Step 3 캔버스 — TG on/off, edge barrier, 경계 기반 seed·텍스트 기반 영역 등 guidance 편집. 분할선·초안은 누른 자리와의 거리로 고르고(`lineHitsAt`), 고른 요소 옆에 삭제 버튼(`.canvas-delete-pop`)을 띄운다. 지우기 보정 도구(`mask`)는 붓 획·Shift 사각형·클릭 다각형(`addMaskPolygonPoint`·`closeMaskPolygon`)을 `guidance.custom_masks`에 쌓는다(`addCustomMaskShape`). 선택한 R이 있으면 그 R의 기록(자홍), 없으면 자동 배정 기록(주황)이며, 분석 뒤 넓어진 OCR crop(`ocr_crop_rect`)을 자홍 점선으로 그린다 |
| `frontend/src/OverlayCanvas.jsx` | Step 5 캔버스 — 오버레이 안전 영역 이동/리사이즈/회전, eraser rect 편집. 화면 기준 3px 이상 끌었을 때만 수동 위치로 저장 |
| `frontend/src/keymap.js` | 단축키 단일 정의(키 조합, 탭 범위, 조건, 동작 id, 설명). App 디스패처·툴바 tooltip·도움말이 읽고, `tests/test_docs_sync.py`가 `docs/editor_manual.html` 단축키 표와 대조 |
| `frontend/src/viewportControls.js` | 두 Konva 캔버스 공용 보기 조작 — 휠=이동, 핀치·Ctrl/Cmd+휠=확대, Space·휠버튼·Hand 도구 드래그 이동, 맞춤/100%/선택 확대, 터치 핀치·여러 손가락 탭·길게 누르기 |
| `frontend/src/touch.js` | 터치 화면 공용 도우미. 아이패드 판별(`TOUCH_UI`), 캔버스 밖 손가락 거르기, Pencil과 함께 닿은 손바닥을 떨어질 때까지 window 맨 앞에서 막기(`guardPalms`, `isPalmEvent`), 떼는 신호가 빠진 끌기를 마지막 자리에서 끝내기(`watchLostTouchEnd`), Shift·Alt를 대신하는 보조 키 상태. `proof/src/test_touch.mjs`가 검사 |
| `frontend/src/TouchBar.jsx` | 터치 화면에서 상태 줄 자리에 두는 조작 막대. 보조 키는 누르는 동안 켜지고 짧게 누르면 고정된다 |
| `frontend/src/TouchTextSelect.jsx`, `touchText.js` | 터치 화면에서 편집 중인 글자를 보이는 배치 기준으로 고르고, 손잡이와 잘라내기·복사·붙여넣기 메뉴를 띄운다. 입력창은 완전히 투명하게 두어 iPad 자체 선택 표시를 끈다. `proof/src/test_touch_text.mjs`가 계산과 클립보드 처리를 검사 |
| `frontend/src/OcrBatchPrompt.jsx` | 확인한 페이지(영역 분석 탭에서 적용 안 한 변경 없이 넘긴 페이지, `hooks/useReviewProgress.js`가 브라우저에 세션별로 기억)의 비율이 처리 대상 페이지의 60%, 80%를 넘을 때마다 한 번씩 비차단 알림을 띄우고, 시작하면 `image_id: "batch"`로 백그라운드 OCR·번역을 돌린다. 진행 중에는 그 페이지만 편집을 잠그고, 번역이 끝난 페이지는 묶음이 끝나기 전이라도 바로 풀린다(`bgOcr.finishedIds`). 마지막 처리 대상 페이지에 도착하면 60%·80% 설정과 상관없이 항상 `LastPagePrompt`로 남은 페이지(분석 끝, 번역 전) 전부를 번역할지 묻는다(지금 페이지 포함 선택 가능) |
| `frontend/src/OcrJobsDrawer.jsx` | 상단 `번역·작업` 칩(`Alt+4`)으로 여는 공용 슬라이드 드로어. OCR·번역 대기열·실행 버튼·모델·추가 번역 프롬프트·작업 기록·백그라운드 진행 상태를 탭 전환 없이 확인하며, `넓게 보기`로 4단 보드 전환을 지원한다 |
| `frontend/src/TaskProgressModal.jsx` | 페이지 번역·재번역·AI 통번역·효과음 찾기 실행 시 단계·경과 시간·최근 서버 로그를 띄우는 실시간 진행 팝업. 닫아도 서버에서 작업이 계속되며 상단 칩으로 다시 열 수 있다 |
| `frontend/src/PageCropModal.jsx` | 편집기 상단 `자르기·분할` 버튼에서 여는 모달. 좌우·상하 균일 여백 자동 감지·드래그 크롭(`POST /api/page/crop-suggest`, `/api/page/crop`)과 단일 페이지 분할선 드래그 우→좌 2쪽 나누기(`POST /api/page/split`)를 함께 제공한다 |
| `pipeline/image_store.py` | 확정 패치·jobs 이미지·복원 미리보기의 이름과 형식. 새 파일은 무손실 WebP, 읽기는 `.webp`와 `.png` 모두. 이 파일들은 하드 링크를 나눠 쓰므로 `cv2.imwrite`로 제자리에 쓰지 않는다 |
| `pipeline/page_crop.py` | 단일 페이지 크롭·분할 시 외부 원본을 건드리지 않고 프로젝트 소유 PNG로 저장하며, 기존 CV·TG·영역·가이드·오버레이·AI 복원 패치·최종 출력의 좌표와 크기를 함께 보정·분할한다 |
| `pipeline/page_rebase.py` | 통번역 이미지를 입력으로 바꾸며 이전 입력 링크·분석·번역·최종 출력을 프로젝트의 work/page_rebase로 옮기고, 되돌리면 전환 뒤 작업을 따로 보관한다. API는 `POST /api/export-recovery/rebase`와 `POST /api/export-recovery/rebase/undo` |
| `pipeline/page_renumber.py` | 프로젝트의 모든 페이지와 연관 작업 파일(`input`, `work/json`, `masked`, `vis`, `sheets`, `speakers`, `page_policy`, `restore`, `image_generation`, `output/final`)을 5자리 순번(`00001…`)으로 2단계 원자적 리네이밍한다 |
| `frontend/src/AiEraseProgress.jsx`, `frontend/src/hooks/useAiEraseJobs.js`, `frontend/src/aiEraseJobs.js` | AI 지우개·효과음 다시 그리기의 진행 카드, 작업 추적(1.5초마다 `/api/restore/job` 조회), 순수 계산과 문구. 통번역 카드와 `.ai-progress-stack`에 함께 쌓인다. 쪽·탭을 옮겨도 이어지고, 끝난 결과는 그 쪽의 영역 분석 화면을 볼 때 띄우며 함께 찾은 효과음도 그때 영역 후보로 넣는다. 새로고침하면 목록은 사라지지만 서버 작업과 적용은 계속된다. 테스트는 `proof/src/test_ai_erase_jobs.mjs` |
| `frontend/src/ImageGenProgress.jsx` | 편집기의 AI로 통번역·내보내기 탭 이미지 생성(`/api/export/generate-missing/stream`)의 비차단 진행 창. 모델·페이지·경과 시간과 서버 진행 메시지 마지막 4줄을 보여 준다. 생성 중에는 그 페이지만 잠그고(`App.jsx`의 `selectedInImageGen`), 이미지 생성(export) 작업은 화면 전체 잠금(`anyBusy`)에서 뺀다. 이미지 모델은 OCR·번역 모델의 제공자를 따르고(Gemini면 나노바나나), 확인 창에 따라간 모델을 적는다 |
| `frontend/src/ShortcutHelp.jsx` | `?`로 여는 단축키 도움말. 현재 탭의 keymap 항목을 묶어 표시 |
| `frontend/src/AreaPicker.jsx` | 효과음 다시 그리기 창 왼쪽의 위치 지정. 쪽 이미지 위를 드래그해 사각형을 더하고(원본 좌표 `[x, y, w, h]`, 한 변 8px 이상, 최대 8곳), 사각형 안을 클릭하면 오른쪽 목록의 같은 번호 칸을 고른다(겹치면 작은 것). 번호 태그의 `×`로 뺀다 |
| `frontend/src/SfxRedrawEditor.jsx` | 효과음 다시 그리기 창의 본문. 왼쪽 원본 쪽(`AreaPicker`), 오른쪽은 지정한 곳마다 `잘라낸 그림 → 그릴 한국어` 한 줄. 줄마다 `추천 받기`(`sfx-suggest`)와 접어 둔 원문·배치 지시가 있고, 대응표는 목록 아래에 접어 둔다 |
| `frontend/src/sfxAreas.js` | 효과음 지정 목록의 계산(추가·수정·클릭 판정·요청 모양). 테스트는 `proof/src/test_sfx_areas.mjs` |
| `frontend/src/SfxReferencePanel.jsx` | 효과음 다시 그리기 창의 효과음 대응표(목록 아래에 접어 둠, 참조용, 자동 적용 없음). 상시 노출하지 않는다. 원문(모델 제안의 읽기가 있으면 그것)과 맞는 읽기를 위로 올리고(`frontend/src/sfxReference.js`의 `matchScore`), 검색은 읽기·한국어·뜻으로 한다. 한국어 칩을 누르면 고른 번호의 한국어 칸에 채운다 |
| `frontend/src/ProjectSettingsDialog.jsx`, `OcrModelSelect.jsx` | 편집기 상단 "AI 설정" 창. 글자인식·번역 모델과 이미지 AI 경로(`ImageRouteSettings`)를 한곳에서 보고 프로젝트에 저장한다. 모델 선택 상자는 번역·작업 드로어와 함께 쓴다 |
| `frontend/src/ProjectRedrawDialog.jsx` | 홈 프로젝트 메뉴의 "전체 다시 그리기" 창. 폰트 세트·글자 크기를 골라 `/api/session/overlay-font-scale`(`redraw: true`)로 그려 둔 쪽을 모두 다시 그린다. 진행 상태는 `App.jsx`가 들고 있다 |
| `frontend/src/FontCandidateDialog.jsx` | 글자 입히기의 "글꼴 후보" 창. 고른 박스의 대사를 한 번에 15개 글꼴로 그려 보여 주고, 누르면 Etc 글꼴로 적용한다. |
| `frontend/src/SourceFontDialog.jsx` | "원본 글꼴 맞추기" 창. 원본 서체 종류별 예시를 보여 주고 종류마다 글꼴을, 원본 크기에 곱할 배율을 정해 전체에 적용한다. |
| `frontend/src/EraseRegionPicker.jsx`, `eraseRegionView.js` | AI 지우개 영역 모드 확인 창의 본문 그림. 선택 영역 둘레만 잘라 보여 주고(쪽 전체 보기 전환) 영역을 눌러 함께 지울 영역을 고른다. 자를 범위 계산은 `eraseRegionView.js`(`proof/src/test_erase_region_view.mjs`) |
| `frontend/src/AiErasePanel.jsx` | 영역 분석 탭의 AI 글자 지우기. 텍스트 기반 영역의 "지우기" 줄 `AI` 칸(`App.jsx`)이 여는 확인 창(경로·시간·비용 안내, 취소 포커스, Esc 닫기)에서 시작한다. 쪽 전체는 상단 `⋯` 메뉴의 `AI로 쪽 전체 지우기`가 같은 확인 창을 쪽 모드로 연다(`App.jsx`의 `aiEraseTarget`). 오른쪽 패널에는 적용됨·오류 상태일 때만 카드가 뜬다. 보낸 작업은 `App.jsx`의 `useAiEraseJobs`가 지켜보고, 서버가 끝나는 즉시 적용한다. 영역 모드 결과는 같은 영역 패치만, 쪽 전체 결과는 이전 쪽 전체 패치만 교체한다. 적용된 패치 목록은 `onPatches`로 `App.jsx`에 알려 `AI` 칸의 선택 표시에 쓴다. 카드의 `×`는 카드를 `AI 지움 N건` 칩으로 접고 그 상태를 `localStorage`(`ai-erase-card-collapsed`)에 저장해 쪽을 옮겨도 유지한다(칩을 누르면 펼침). 오류일 때는 접어 두었어도 카드가 보인다. 영역 모드 확인 창에서 `글자 지우기`/`효과음 다시 그리기`를 고른다. 다시 그리기 본문은 `SfxRedrawEditor.jsx`이고, 위치는 모두 직접 지정한다(자동 찾기와 영역 자동 채움은 신뢰도 문제로 뺌, 사용자 결정 2026-12-28). `areas`(`[{rect, korean, original, layout}]`)로 보내 이미지 요청은 한 번만 하고, 결과는 효과음마다 `scope=area` 패치(`area_rects` 하나, `job_id` 공유) 하나씩 남아 따로 되돌리거나 다시 그릴 수 있다. 겹치는(0.5 이상) 이전 지정 패치만 교체한다. 진입점은 `AI 도구 ▾` 메뉴와 선택 정보의 `효과음 다시 그리기`이며 둘 다 빈 목록으로 연다. 이미지 경로(기본·OpenAI API·Vertex NB3·Codex)는 `localStorage`(`ai-erase-engine`)에 기억한다 |
| `frontend/src/FloatingPanel.jsx` | 캔버스 위 드래그·접기 플로팅 패널(`guidance-inspector` 등). 창 오른쪽 끝 기준 위치를 기억하고 선택 영역과 겹치면 자동으로 비킨다 |
| `frontend/src/OriginalFocusPane.jsx` | 글자 입히기 탭 왼쪽 원본 패널. 캔버스에서 박스를 클릭해 확대할 때 원본도 같은 영역(`focusRect`)으로 연동 확대한다 |
| `frontend/src/DialogHost.jsx`, `dialogs.js` | 브라우저 기본 `confirm()`/`prompt()`를 대체하는 앱 내 확인·입력 대화상자(`askConfirm`, `askText`). 위험 동작은 취소 버튼에 먼저 초점을 둔다 |
| `frontend/src/SpeakerPicker.jsx` | 영역 분석 탭 화자 지정 `9`(기타) 단축키로 여는 전체 인물 검색 선택 창 |
| `frontend/src/SourceLinks.jsx` | 프로젝트 원본 폴더 연결 상태 확인 및 해시 기반 재연결 미리보기·적용 컨트롤 |
| `frontend/src/PageJump.jsx` | 상단 파일 이동의 `[쪽 번호] / 전체 쪽수` 입력. Enter나 포커스 이탈 때 이동하고, 범위 밖 번호는 가까운 쪽으로 맞춘다 |
| `frontend/src/DialogueList.jsx` | 글자 입히기 탭 오른쪽 패널의 대사 리스트 — 읽는 순서, 원문·번역, 확인/질문 상태, 빈 번역 경고, 필터. Shift/Cmd+클릭으로 여러 박스를 고르면 `extraKeys`에 든 행을 `grouped`로 강조하고, 클릭 이벤트를 `onSelect(rid, event)`로 넘긴다. 상태 계산과 J/K/Y/Q 동작, 다중 선택 처리는 `App.jsx`가 맡는다 |
| `frontend/src/DialogueDock.jsx` | 데스크톱(폭 601px 이상) 글자 입히기의 상태 줄 대사 줄. 마우스를 올리면 `DialogueList`를 가로로 열고, 누르면 고정한다 |
| `frontend/src/App.jsx` | 세션 관리, 이미지 목록·페이지 선택, 워크플로우 탭(분석/OCR/오버레이/내보내기)의 편집 상태와 화면 조립. 탭끼리 함께 쓰는 상태(선택 페이지, guidance·overlayGuidance, 편집 버전, 단축키 디스패처)는 여기 두고, 따로 떼어 낼 수 있는 상태 묶음은 아래 `hooks/` 훅이 맡는다. Action History의 텍스트 기반 줄에서 LaMa 강제 토글(`manual_regions[].inpaint_engine = "lama"`). 선택한 텍스트 기반 영역(자동·수동 모두)은 도구 모음 LaMa 버튼·오른쪽 패널로 영역 키에 고정하며(`guidance.inpaint_engine_overrides = [{target_key, engine: "lama"}]`), 분석 적용 때 Step 3가 반영한다 |
| `frontend/src/main.jsx` | React 엔트리포인트 |
| `frontend/src/hooks/useRecentSessions.js` | 홈 최근 프로젝트 목록: 정렬(브라우저에 기억), 12개씩 이어 받기, 프로젝트 메뉴 열림 상태 |
| `frontend/src/hooks/useDialogFocus.js` | 창이 열려 있는 동안 초점을 창 안에 두고, 닫으면 원래 자리로 되돌림 |
| `frontend/src/hooks/useBusyTasks.js` | 화면을 잠그는 작업 종류별 진행 표시(`busyTasks`)와 중복 실행 잠금, `runTask` |
| `frontend/src/hooks/useAutoAnalysis.js` | 영역 분석 탭에서 보고 있는 페이지 자동 분석과 다음 페이지 미리 분석(설정, 기본 켜짐, 뒤 5장까지). 두 effect의 실행 순서(자동 분석 → 미리 분석)는 App이 훅을 부르는 자리로 지킨다 |
| `frontend/src/hooks/useWorkspaceResume.js` | 서버 재시작·새로고침 뒤 보던 프로젝트·페이지·탭으로 돌아가기, 프로젝트별 마지막 페이지 기억 |
| `frontend/src/hooks/useExportSettings.js` | 내보내기 탭 이미지 생성 설정·후보 선택·로그. OCR·번역 제공자를 바꾸면 이미지 모델을 같은 제공자로 맞춘다 |
| `frontend/src/hooks/useTopbarMenu.js` | 영역 분석 상단 `기록`·`⋯` 펼침 메뉴 상태와 바깥 클릭·Esc 닫기 |
| `frontend/src/hooks/useGlobalKeyboard.js` | 캡처 단계 keydown을 App 단축키 디스패처로 넘기는 전역 리스너, 캔버스 클릭 시 입력칸 포커스 해제, 단축키 알림(`useShortcutToast`) |
| `frontend/src/hooks/useReviewProgress.js` | 확인한 페이지 집계, 60%·80%·마지막 페이지 번역 알림과 프로젝트별 자동 번역, 대사 검수 상태(세션별로 브라우저에 기억) |
| `frontend/src/hooks/useSpeakerNotes.js` | 영역 분석 탭 화자 지정(작품 메모 인물 표, 숫자 단축키)과 영역별 번역 메모 |
| `frontend/src/storage.js`, `overlayNormalize.js`, `overlayHistory.js`, `guidanceHistory.js`, `ocrStatus.js`, `reviewProgress.js`, `workspaceResume.js` | `App.jsx`에서 떼어 낸 순수 함수 모듈. React 없이 `proof/src/test_*.mjs`가 `proof/src/frontend_module_loader.mjs`로 불러 검사한다(`npm test`) |

프론트엔드 코드를 수정하면 `frontend/`에서 `npm install`(최초 1회) 후 `npm run build`로 `web/app.bundle.js`를 다시 생성해야 한다. `web/app.bundle.js`는 결과물이므로 커밋 대상이며, 앱을 실행만 할 때는 Node.js가 필요 없다.

### `run_pipeline.py`

CLI 진입점. 단일 이미지 또는 폴더 배치 처리.

```bash
python run_pipeline.py --input image.jpg --output output/ [--force] [--workers 4] [--ocr-model gpt-6.1-terra] [--pre-ocr]
```

- 입력은 `input_preprocessor.prepare_pipeline_inputs()`로 정리한다(가로 2페이지 spread는 `{work_dir}/split_input/`에 분할).
- 단일 이미지도 폴더와 같은 `run_batch_images()` 경로를 쓴다. 최종 결과는 `{output}/final/`에 저장된다.
- `--keep-cache` 없이 끝나면 중간 파일을 지운다. `--pre-ocr`(Step 3까지)일 때는 유지한다.

### `scripts/run_debug_pipeline.py`

Debug 이미지를 `pipeline_runner.run_single_image()`로 처리한다.

- 최종 결과와 중간 파일을 모두 `proof/Debug/`에 모은다.
- 처리 후 tight TG 생성과 `scripts/visualize_debug.py` 시각화를 시도하지만, 둘 다 구 경로·구 파일명(`pipeline/cluster_cv_v5.py`, `{번호}_cv.json` 루트 배치)을 기대해 현재 산출물 구조에서는 경고만 남긴다.

### `scripts/visualize_debug.py`

Debug 산출물 시각화 도구다.

- 입력: `temp_output/Debug/`의 `{번호}_cv_clusters_v5.json`, `{번호}_integrated.json` (구 파일명 기준)
- 출력: `temp_output/Debug/{번호}_debug.jpg`
- 빨간색: sentence/union bbox
- 파란색: matched cluster bbox
- 초록색: line bbox

### 기타 `scripts/` 운영·일괄 처리·진단 스크립트

| 파일 | 역할 |
| --- | --- |
| `scripts/run_page_flow.py` | 한 페이지를 편집기와 같은 흐름(`bind → analyze → regions → erase → final`)으로 처리해 프로젝트에 R·배경 패치·오버레이 기록 |
| `scripts/series_batch.py` | 권 단위 일괄 처리: 프로젝트 생성 → 스크리닝 → 대상 페이지를 편집기 흐름으로 처리 |
| `scripts/series_translate.py` | 권 단위 LLM 스크리닝 및 선별 페이지 이미지 모델 통번역 |
| `scripts/sfx_draw.py` | 확인을 마친 효과음 목록대로 쪽당 한 번 이미지 모델을 불러 효과음만 다시 그리고(속 빈 글자·외곽선 같은 글자 외형은 원본에서 읽어 지시문에 적음), 같은 요청으로 그림 위의 글(텍스트 기반)도 지워 배경을 잇는다. 한글 대사는 앱이 얹는다. 바뀐 곳만 효과음별 배경 복원 패치로 남긴다. 대사가 없는 쪽도 패치가 있으면 완성본을 만든다(`app.py`의 `wordless_page_has_output`). 고른 바탕의 작은 글씨는 85%로 줄여 얹는다(물건·화면 글씨는 제외). |
| `scripts/running_title.py` | 쪽 위아래 가장자리에서 같은 자리에 되풀이되는 작품 제목을 찾는다(`find`: 찾기·판정·견본, `sample`: `title.json`을 고친 뒤 견본만 다시, `apply`: 모든 쪽에 붙이고 앱 글자는 숨김). 대사를 넣은 뒤, 효과음 스크리닝 전에 실행한다. 이미지 생성 없음. 다음 권은 `--from <앞 권 폴더>`로 같은 문구와 글꼴을 이어 쓴다 |
| `scripts/site_watermark.py` | 수집 사이트가 같은 자리에 찍은 반투명 색 글자를 여러 쪽에서 재어 투명도를 거꾸로 풀고 밑그림을 되살린다(`find`: 찾기·견본, `apply`: 쪽마다 작은 패치로 얹기, `clean --out <새 폴더>`: 가져오기 전에 워터마크를 걷어 낸 사본 폴더 만들기). 이미지 생성과 모델 호출이 없고 원본 파일은 바꾸지 않는다. 통번역한 쪽은 완성본이 바뀌지 않는다 |
| `scripts/balloon_background.py` | 배경이 비치거나 회색·무늬가 있는 말풍선이 하얗게 칠해진 곳을 찾아, 원본에서 글자만 걷어 낸 그림으로 되돌린다(기본: 찾기·견본, `--stage apply`: 고정 패치와 대사 흰 외곽선 적용, `--skip`/`--only 쪽:영역`). 비용 없음. 효과음을 그린 뒤에 돌린다. |
| `scripts/retire_drawn_regions.py` | AI가 한글까지 그린 자리에 글만 비운 채 남은 영역을 지운다. 쪽마다 백업하고, 남은 영역이 달라졌는지 적는다. 글상자로 대사를 옮겨 적은 말풍선은 건너뛴다. |
| `scripts/sfx_screen.py` | 대사까지 렌더한 쪽에서 남은 일본어 효과음을 찾아 프로젝트의 work 폴더에 쪽별 목록과 확인용 HTML을 생성. 대사로 잡혔어도 손글씨(혼잣말·숨소리·작은 효과음), 화 제목, 칠판·물건 글씨는 그릴 목록에 넣고, 인쇄체 대사와 내레이션만 앱 글자로 둔다. `--stage learn`은 확정한 번역을 작품 공통 어휘집 `pipeline/sfx_lexicon.json`에 더한다. 마지막에 원본 한 장으로 상자를 다시 잡고 확대한 글씨로 읽기·번역을 다시 정한다 `--stage left`는 그린 뒤 남은 일본어 쪽과 번역이 빈 영역이 있는 쪽을 마지막 줄에 모아 적음 |
| `pipeline/background_restore.py`의 `lettering_over_bubbles` | 다시 그린 효과음은 말풍선 아래층에 놓이지만, 경계선 위에 걸친 글씨의 획(패치의 `ink_png`, `scripts/sfx_draw.py`의 `attach_ink`가 저장)은 말풍선 위에 올린다. PSD 내보내기도 같은 함수를 쓴다 |
| `scripts/series_triage.py` | 20쪽 썸네일 시트로 표지·캐릭터 소개·컬러 일러스트 등 특별 페이지 저비용 선별 |
| `scripts/series_select.py` | 로컬 분석 결과(Step 1~3)를 기준으로 AI 처리 대상 페이지 선별 |
| `scripts/series_spend.py` | 프로젝트 누적 지출 추정 및 예산 한도(`--limit`) 검사 |
| `scripts/cover_title_redraw.py` | 표지 작품명 영역만 크롭해 이미지 모델로 한국어화 후 원본에 합성 |
| `scripts/prepare_workspace.py` | 데이터 홈(`~/ComicTranslator`) 기본 폴더와 안내 생성 |
| `scripts/migrate_workspace.py` | 로컬 작업 데이터를 APFS clone 백업과 함께 데이터 홈으로 이전·롤백 |
| `scripts/migrate_images_to_webp.py` | 예전 프로젝트의 AI 결과 조각·jobs 이미지·미리보기를 무손실 WebP로 변환. 픽셀 비교 뒤에만 PNG를 지우고, 최근 24시간 안에 바뀌었거나 앱이 처리 중인 프로젝트는 건너뛴다(`--include-recent`는 24시간 조건만 끈다). 기본은 dry-run |
| `scripts/migrate_input_sources.py` | 일반 페이지를 해시 일치 원본 폴더에 재연결하고 분할 조각을 프로젝트 소유로 보존 |
| `scripts/probe_lama_shape_memory.py`, `scripts/probe_step3_memory.py` | LaMa(MPS) 입력 크기 변화·Step 3 반복 호출 메모리 footprint 진단 ([조사 메모](BATCH_MEMORY_GROWTH_NOTES.md)) |

## Proof 영역

proof/ 폴더는 파이프라인 검증 전용 임시 실행 영역이다. `--work-dir proof/ --output proof/`로 실행하면 다음처럼 쌓인다. 예전 실험이 남긴 `flood_vis/`, `ocr_sheets/` 같은 폴더가 함께 있을 수 있다.

```text
proof/
  json/              *_cv.json, *_text_groups.json, *_regions.json, *_integrated.json
  masked/            *_masked.jpg
  sheets/            *_indexed_sheet.jpg
  vis/               *_bubble_vis.jpg
  merge/             *_merge.jpg (bubble_vis 좌 / final 우)
  final/             *_final.jpg
  src/               검증 보조 스크립트 (삭제 금지)
```

### `pipeline/vis/visualize_inflection_candidates.py` — shared flood split 후보 시각화

실제 구현은 `pipeline/vis/visualize_inflection_candidates.py`에 있다. `proof/src` wrapper는 제거됐다.

### inpaint 후보 검증 (현재 리포지토리에 wrapper 없음)

실제 구현은 `pipeline/experimental/inpaint_candidate.py`에 있다. 모듈을 직접 호출한다.

## Batch 영역

### `batch/submit_batch_folder.py`, `receive_batch_result.py`, `check_all_batches.py` — OpenAI Batch API

대용량 OpenAI 이미지 Batch API 실험/운영용이다. Free tier에서 실제 대용량 작업이 막히는 문제가 확인되어 메인 파이프라인과 분리했다. 현재는 레퍼런스 목적으로 보존한다.

## Pipeline 파일

### `pipeline/cloud_vision_api.py`

Google Cloud Vision OCR wrapper다. REST API(API Key, `CLOUD_VISION_API_KEY`) 방식으로 단일화됐다.

- 파이프라인은 CLI(`cloud_vision_api.py <image> <out_json>`)로 이미지마다 1회 호출한다. 예전 3x3 그리드 묶음 호출(`detect_text_grid()`)은 없어졌다.
- `CloudVisionAPI.detect_document_text(preprocess="upscale2x_clahe")`: 2배 확대 + CLAHE 전처리 후 `DOCUMENT_TEXT_DETECTION`으로 단어 단위 bbox + confidence를 얻고, 좌표를 원본 크기로 되돌린다.
- languageHints `["ja", "en"]`을 요청에 넣는다.
- API 호출이 실패하면 CLI는 결과 파일을 쓰지 않고 exit 1로 끝난다. 빈 배열을 저장하면 이후 단계와 app CV 캐시가 "텍스트 0개"를 성공으로 굳히기 때문이다. 연결 오류 메시지에 섞인 API 키는 `***`로 가린다.
- 출력은 이후 `text_group_builder_v2.py`가 읽는 Vision JSON이다.

**OCR 타입 변경 이력**: `TEXT_DETECTION` → `DOCUMENT_TEXT_DETECTION` 으로 전환했다.
파이프라인 경로(`detect_document_text`)는 `DOCUMENT_TEXT_DETECTION`을 사용한다. `detect_text()`(`TEXT_DETECTION`)는 남아 있지만 파이프라인에서 호출하지 않는다.
`TEXT_DETECTION`은 짧은 텍스트 조각에 유리하지만 세로쓰기 만화 말풍선처럼 문맥이 있는 레이아웃에서는 `DOCUMENT_TEXT_DETECTION`이 행/단 구분 정확도가 높아 clustering 품질이 개선됐다. 특히 큰 말풍선의 텍스트 블록 인식률이 향상됐다.

### `pipeline/text_group_builder_v2.py`

Cloud Vision OCR 결과를 Text Fragment → Text Line → Text Group 3단계로 병합한다. 구 `text_group_builder.py`는 이 파일로 통합됐다(사본은 `archive/experiment/src/`).

> 파일명/변수명의 `cluster`는 개념상 **Text Group**에 해당한다. 실제 파일명(`_text_groups.json`)과 코드 내 변수명은 유지한다.

- `build_text_groups_v2()`: 진입점. CLI는 `python -m pipeline.text_group_builder_v2 <cv_json> <out_json> [image_height]`
- `pass1_create_lines()`: Text Fragment → Text Line, 같은 세로줄 기준 BFS 병합
- `repair_line_fragments()`: Pass 1.5. 같은 열이 조각난 Text Line을 가드 조건 안에서 재병합 (기본 ON)
- `filter_furigana_lines()`: 후리가나로 보이는 작은 Text Line 제거
- `pass2_create_clusters()`: Text Line → Text Group, 4-stage rule 병합
- `expand_x_adjacent()`: Pass 2.5. 인접 열만 보수적으로 묶음 (기본 ON)
- `consolidate_clusters()`: Pass 3. 공격적 재병합 (기본 OFF)
- `_format_text_groups()`: 일본어 세로쓰기 기준 오른쪽→왼쪽, 위→아래(`-x, y`)로 정렬하고 `text_group_id`를 1부터 부여

Text Group이 FloodFill의 **Anchor Text Group** seed 후보로 사용된다.

### `pipeline/dialogue_extractor.py`

이 파일을 포함한 최종 처리 기준 해석은 `pipeline/region_types.py`를 공통으로 사용한다. `region_processing_basis()`는 기존 `type: bubble/unboxed`를 각각 `boundary_based/text_based`로 읽으며, 기존 타입이 파생 필드보다 우선한다. `regions_with_processing_basis()`는 API 응답의 메모리 복사본에만 필드를 추가하므로 기존 캐시 파일은 수정하지 않는다. `source_method`와 검출기 내부 후보 분류는 이 두 처리 기준과 구분한다.

Step 3 진입점이다. `pipeline_runner`가 `python -m pipeline.dialogue_extractor <image> <text_groups> <masked> <regions> <indexed_sheet> --output-vis-path <bubble_vis>`로 호출하고, `app.py`는 guidance 재적용 때 `build_dialogue_sheet()`를 직접 import한다.

- `build_dialogue_sheet()`: ① `bubble_detector.build_ocr_region_sheet()`로 경계 기반 검출·마스킹 → ② 텍스트 기반 영역의 글자를 LaMa(`simple_lama_inpainting`)로 지움 → ③ 두 종류 crop을 읽기 순서(`reading_order.reading_sequence`, 칸 여백 기반)로 모아 indexed OCR sheet + `regions.json` 저장
- 편집기 guidance(`manual_regions`, `manual_seed_points`, `virtual_walls`, `split_guides`, suppressed region)를 인자로 받아 반영한다.
- 단계 함수(2026-11-11 분할, 동작 변경 없음): 검출·가이드 반영 `_detect_and_apply_guides` → 마스킹 준비 `_init_masking_state` → 경계 기반 crop `_build_bubble_crops` → 수동 텍스트 박스 `_add_manual_unboxed_crops` → 텍스트 기반 후보 `_eligible_unboxed_groups` → 글자 지우기 `_erase_unboxed_clusters` → 마스크 마무리·저장 `_finalize_masked_image` → 출력 region `_build_output_regions` → indexed sheet `_write_dialogue_indexed_sheet`. `build_dialogue_sheet()`는 이 순서로 부르고 읽기 순서 정렬·지우기 보정 OCR 반영·`regions.json` 저장만 직접 한다.
- 수동 분할선(`split_guides`, `_split_region_variants`): 사용자가 그은 선은 초안이다. `_manual_split_targets`가 선이 가로지른 영역을 고르고, `_snap_manual_line_to_defects`가 가까운 잘록한 목(오목점 쌍)으로 옮겨 그 구간만 끊는다(`_cut_by_segment`). 후보가 없으면 그은 선 그대로 가른다. 같은 영역의 초안은 나중 것이 우선이고 모두 `split_guide_ids`에 남는다. TG와 상관없이 모든 조각을 남긴다. TG는 놓인 쪽 조각에 붙고, TG 없는 조각도 영역으로 남는다(필요 없으면 사용자가 지운다). 선을 가장자리에 걸쳐 그어 생긴 자투리(짧은 변 6px 미만 또는 부모 넓이 1.5% 미만, TG 없음)만 버린다(`_is_split_sliver`).
- region별 `safe_text_rect`(`_compute_safe_text_rect`)와 `mask_centroid`(`_compute_mask_centroid`)를 계산해 `regions.json`에 기록한다. Step 5 배치의 기준값이다.
- LaMa 실행 장치(`_lama_device`): `LAMA_DEVICE`(cpu|mps|cuda)가 없으면 cuda → mps → cpu 순으로 고른다. M3 Pro에서 MPS는 첫 호출(GPU 준비)이 CPU보다 조금 느리고 이후 호출은 약 3배 빠르며, 결과 차이는 최대 수 단계(0〜255)다. MPS 초기화가 실패하면 CPU로 돈다. 상주 서버는 모델을 프로세스 안에 올리지 않는다. `app.create_app()`이 `set_lama_provider`로 작업 프로세스 대리 객체(`pipeline/lama_worker.py`)를 등록하고, Step 3 재적용과 `background_restore`가 그 작업 프로세스 하나를 같이 쓴다. Step 3 서브프로세스·CLI는 등록하지 않으므로 `_load_lama_in_process`로 직접 올린다.
- LaMa 동시 실행 제한(`_acquire_lama_process_slot`): 분석은 페이지마다 Step 3 프로세스를 따로 띄우고, LaMa를 올린 프로세스는 2〜3.7GB를 쓴다. 그래서 LaMa를 올리기 전에 임시 폴더의 슬롯 파일(`comic_translator_lama_slots/slotN.lock`)에 배타 잠금을 걸어, LaMa를 쓰는 프로세스를 머신 전체에서 `LAMA_MAX_PROCESSES`개(기본 2)로 묶는다. 자리가 없으면 기다리고, 슬롯은 프로세스가 끝날 때 풀린다. 상주 서버의 LaMa 작업 프로세스가 살아 있는 동안 슬롯 하나를 쓰므로 1로 줄이지 않는다. fcntl이 없는 Windows에서는 제한하지 않는다.
- 수동 Edge 지우기(`_manual_edge_barrier_regions`): 설계는 "새는 길에 벽을 세워 그 한계선까지만 채운다"이다. 수동 box는 한계선이라 `run_edge_barrier_rescue(confine_to_walls=True)`로 ROI를 box+16px로 줄이고 box 바깥을 전부 장벽으로 막아(`_block_outside_rect`) 채우기가 넘지 못하게 한다. 벽은 box 바깥쪽으로 칠하고(`_draw_virtual_walls`), 시작점은 box 안의 밝은 비장벽 픽셀로 옮기며(`_free_seed_inside_rect`), 안쪽 3px 침식은 하지 않는다. 앵커 가드·ROI 변형 후보는 쓰지 않는다. 박스가 한계선이므로 TG가 없어도 박스 가운데의 밝은 점에서 채우고, 성공 판정은 채운 넓이만 본다(TG 덮는 비율·페이지 비율은 보지 않는다). 박스 사각형을 그대로 쓰는 것은 채우기가 실패했을 때뿐이다. 편집기에서 수동 가이드가 만든 R을 지우면 가이드를 함께 지우고, 예전에 제외 기록만 남은 가이드는 페이지를 열 때 `regionExclusion.js`의 `pruneDeletedManualGuides`가 정리한다(가이드 id → 사각형 겹침·생성 시각 순으로 맞춤). 텍스트 기반 R의 크기 조절은 R의 가이드 id로 그 가이드를 고치고, 예전에 크기 조절마다 새로 쌓인 옛 가이드는 `pruneSupersededResizeGuides`가 정리한다(새 가이드가 옛 가이드의 원래 자동 영역 키를 물려받음). TG가 없으면 테두리에 붙은 글자가 테두리와 한 덩어리 장벽이 되어 그 자리가 비므로, 채운 영역의 볼록 껍질 안쪽에 파인 작은 자리 중 어두운 픽셀(글자)이 있는 곳을 메운다(`_fill_text_notches_in_edge_mask`, 영역 넓이의 8% 이하). 방사형처럼 가시가 파고들어 채우기가 글자를 둘러싸지 못하면, 글자 줄(열)별 영역 안의 어두운 덩어리만 마스크에 더해(`_include_text_pixels_in_edge_mask`) 지운다. 줄 영역 안에 통째로 들어가는 덩어리(글자·후리가나)는 전부, 영역 밖 가시와 이어진 덩어리는 글자 줄 안쪽만 더하므로 방사선은 보존된다.
- 영역 자동 검출 캐시(`_detect_regions_cached`): `build_ocr_region_sheet`는 이미지와 유효 텍스트 그룹만으로 결정되고 수동 가이드와 무관(수동 벽 없이 호출)하다. 그래서 (이미지 경로·mtime·크기·유효 TG 내용 해시)를 키로 서버 프로세스 메모리에 최근 6페이지까지 보관해, 가이드만 바꿔 다시 분석할 때 이 단계를 건너뛴다. 결과는 캐시 없는 전체 재분석과 같다(regions·마스크·시각화 동일 확인). 22번 페이지 재분석 0.94초가 0.41초가 된다. 이미지나 텍스트 그룹이 바뀌면 키가 달라 다시 검출한다.
- 제외 영역 판정(`build_dialogue_sheet`): 화면은 마스크로 줄어든 출력 사각형으로 제외 키를 저장하므로, 크롭을 만들기 전에 `bubble_rect`를 마스크 경계로 맞추고 제외를 한 번 더 판정한다. 맞추지 않으면 제외한 넓은 영역이 살아남아 그 안의 수동 텍스트 박스가 `_dedupe_dialogue_crops`에서 중복으로 지워진다.
- 기본 엔진(`DEFAULT_UNBOXED_INPAINT_ENGINE`): 자동·수동 텍스트 기반 영역은 배경 분류와 상관없이 LaMa로 지운다. Telea는 `inpaint_engine_overrides`로 고정할 때만 쓴다. 배경 분류는 마스크 방식 선택에만 쓴다. Telea는 흑백 원고의 흰 바탕 나레이션용이고, 컬러 무늬·반투명 말풍선에서는 색 덩어리 모자이크가 된다. 사용자가 엔진을 지정한 영역은 그대로 둔다.
- 지우기 보정(`custom_masks`): 자동 분석이 애매하게 놓친 자리를 사람이 칠해 지정한다. 항목은 `{id, mode: "add", strokes: [{points, width}], rects, polygons}`이고, R을 지정해 칠한 기록에는 `instance_ref`·`region_ref`·`target_key`·`snapshot`·`display_region_id`가 붙는다(편집기 `EditorCanvas.jsx` `addCustomMaskShape`, R마다 기록 하나와 지정 없는 기록 하나). Step 3는 두 가지를 한다. (1) 모든 지우기가 끝난 결과 이미지에 칠한 곳을 흰색으로 칠한다(`_whiten_custom_masks`, 페이지 좌표라 영역이 바뀌어도 계속). (2) 영역 참조가 붙은 뒤 모양마다 붙을 영역을 정해(`_custom_mask_target_index`: R 지정 기록은 `region_refs.resolve_instance_record`와 POLICY `custom_mask`, 인스턴스 참조가 약하면 `target_key`; 지정 없는 기록은 OCR 대상(경계 기반은 영역 마스크, 그 밖은 사각형)과 가장 많이 겹치는 영역) 그 영역의 OCR 시트 crop에 칠한 픽셀을 원본에서 붙인다(`_attach_custom_masks_to_ocr`). crop이 넓어지면 `regions[].ocr_crop_rect`(crop 원점)·`custom_mask_ocr`를 남기고 `sheet_rect`를 다시 계산한다. `bubble_rect`·`unboxed_rect`·마스크는 바꾸지 않아 글자 배치와 영역 키가 그대로다. `font_style_analyzer.py`는 `ocr_crop_rect`가 있으면 그것을 시트 crop 원점으로 쓴다. 기록은 `regions.json` 최상위 `custom_masks_applied`(`mask_ids`, `strokes`, `rects`, `polygons`, `pixels`, `ocr_regions`, `ocr_shapes`, `not_in_ocr`). 보정이 바뀌면 이전 지우기 결과를 재사용하지 않는다(`stable_keys`). 테스트는 `tests/test_custom_mask.py`.
- LaMa 고정(`inpaint_engine_overrides`): 가이드에 영역 키(`region_binding_key`, 출력 영역과 같게 `unboxed_rect` 기준 `_crop_binding_key`)로 저장하면 Step 3가 자동 판정(Telea·`_engine_for_color`)을 건너뛰고 LaMa로 지운다. 수동 텍스트 기반 영역도 같은 키로 고정할 수 있다. 고정이 바뀌면 이전 지우기 결과를 재사용하지 않는다(`guidance_allows_unboxed_mask_reuse`). 화면에서 텍스트 기반 R의 크기를 바꾸면 `resize_source_key`를 단 수동 텍스트 영역 가이드가 생기고(`EditorCanvas.jsx` `commitTextRegionResize`), 이 가이드가 새로 생겨도 이전 지우기 결과를 재사용하지 않는다. 사용한 엔진은 영역에 `inpaint_engine_used`(`telea`·`lama`)와 `inpaint_engine_source`(`auto`·`forced`)로 기록해 화면이 보여 준다.
- 자동 텍스트 기반 영역(`_select_unboxed_inpaint_mask`): 배경이 선화 섞임·어두움이면 TG 사각형(+8px)을 박스로 보고 수동 텍스트 기반 영역과 같은 글자 마스크로 지운다(`_ubox_style_mask_in_roi`). 글자가 안 잡힐 때만 사각형 전체로 지운다. 사각형 전체를 지우면 머리카락 같은 그림을 LaMa가 통째로 다시 그려 뭉개졌다. 위치마다 글자 색을 따로 정하는 마스크는 흰 글자+검은 외곽선에서 외곽선이 남아 흰 얼룩이 생겨 쓰지 않는다.
- 수동 텍스트 기반 영역(`_apply_manual_ubox_lama`): 박스 안에서 글자 색 픽셀만 마스크로 잡고, 문맥은 박스 바깥 24px까지 본다. 박스가 어두우면 밝은 글자로 보고 마스크를 6px 넓힌다(흰 테두리가 남으면 LaMa가 글자 모양 얼룩을 되살린다). 엔진은 `_classify_inpaint_background` 배경 분류로 Telea/LaMa를 고르고, guidance의 `inpaint_engine: "lama"`가 있으면 그 값이 우선한다.

### `pipeline/bubble_detector.py`

말풍선 검출 코어다. 구 `floodfill_anchor_probe.py`를 Probe → Validation → Rescue → Finalize 4단계 구조로 고도화한 모듈이다(구 파일은 `pipeline/archive/`에 보존).

영역 마스크 침식(2026-11-04): flood 판정은 3px 침식 마스크(`candidate_mask`)로 모양을 보지만, 확정된 영역 마스크는 침식 전 마스크(`filled_mask`)를 쓴다. 자동 Edge 구제(`run_edge_barrier_rescue`)는 3px 침식으로 새는 통로를 끊은 뒤 채운 범위 안에서 같은 만큼 되돌린다. 말풍선 테두리 보호는 흰칠 단계의 침식(`dialogue_extractor`의 `bubble_mask_erode`) 한 번이 맡는다. 예전에는 두 번 침식해 화면 윤곽이 테두리에서 약 5px 떨어졌다(합성 말풍선 기준 5.4px → 1.4px, 테두리 흰칠 0px).

맞닿은 영역의 글 가르기(2027-01-02): 같은 상자를 가진 fallback 글 묶음도 글 줄의 50% 미만만 유효 영역 mask 안에 있으면 합치지 않는다(`_text_share_in_mask`). 자기 글 상자로 되돌려 `text_outside_shared_rect`를 남기고, 뒤의 구조 단계가 말풍선을 찾는다.

**공개 함수:**

- `build_ocr_region_sheet()`: 표준 경로. flood 판정 + split + 흰색 마스킹 + region 메타 생성. `dialogue_extractor`와 `run_masked_vis`가 호출한다.
  단계 함수(2026-11-11 분할, 동작 변경 없음): Probe·Validation `_probe_text_group`(사전 필터 `_prefilter_text_group`, 모양 검증 `_validate_flood_candidate`) → 앵커 정리 `_merge_fallback_anchors_into_valid`·`_attach_english_anchors_to_bubbles` → Rescue `_run_edge_barrier_rescue`(`_edge_rescue_failed_regions`, `_edge_rescue_split_failed_groups`+`_best_edge_partition`, `_edge_rescue_postprocess`; 거절 판정 `_edge_rescue_reject_reason`) → 병합 `_merge_nearby_rescue_regions`·`_merge_same_rect_regions` → Finalize 검증 `_finalize_region_validity` → split·crop `_split_and_crop_regions` → 출력 `_write_masked_outputs`·`_pack_ocr_sheet`·`_write_indexed_sheet`.
- `visualize_anchor_floodfill()`: flood 결과와 region_type 분류 디버그 시각화 (CLI 4인자 모드 전용)

**내부 주요 함수:**

- `_flood_with_fallback()`: 3단계 시드 탐색 — 좌우 바깥 여백 → 중심 근처 → bbox 가장자리 4방향
- `_auto_split_flood_mask()`: 단일/다중 anchor flood region에 inflection split 시도 (CV 미인식 버블 포함 목적)
- `_compute_flood_bimodality(mask, gray)`: flood mask 내부 흑/백 bimodality 계산 (0-1)
- `_is_bubble_shaped(mask, min_solidity)`: flood inner mask solidity로 말풍선 형태 판별
- `_is_dark_bg_text(gray, rect, threshold, expand)`: bbox 주변 평균 밝기로 검은 배경 흰 글자 판별
- `_classify_anchor_region()`: region_type + quality_flags 반환

**판정 흐름 요약** (상세 수치는 모듈 docstring과 [pipeline_guide.html](pipeline_guide.html) 참고):

```
Probe      TG 주변 흰 seed에서 FloodFill (magic-wand 방식)
Validation bimodality·형태 점수로 bubble_region 승격 판정. 탈락은 삭제하지 않고 bbox_fallback으로 강등
Rescue     비율 초과 anchor 합류, Edge Barrier(edge_barrier_flood_rescue.py) 등으로 탈락 후보 구제
Finalize   is_valid 확정 후에만 region_type 부여. 남은 bbox_fallback은 텍스트 기반 후처리 대상
split      2개 이상 anchor 공유 → inflection line (1차) → erosion CC (2차, disjoint bbox 조건) → 모양 분할 (묶음 1개도 대상)
```

region_type 분류 (`_classify_anchor_region`): `bubble`, `narration_like`, `noise_like`, `failed_candidate`. `dark_bg_text`, `symbol_only`, `metadata` 후보는 flood 전에 걸러진다.

> 필터 체계 상세 → [FLOODFILL_MASKING_PROGRESS.md](FLOODFILL_MASKING_PROGRESS.md)
> 표준 경로 연결 상태 → [PIPELINE_STATUS.md](PIPELINE_STATUS.md)

### Step 3 보조 모듈

| 파일 | 역할 |
| --- | --- |
| `pipeline/edge_barrier_flood_rescue.py` | 열린 말풍선 경계를 edge barrier 기반 flood로 구제 (`run_edge_barrier_rescue_auto()`). 수동 edge guidance도 이 경로를 탄다 |
| `pipeline/unboxed_text_detector.py` | 텍스트 기반 처리 후보를 TextGroup 기반 local mask로 검증 (`extract_unboxed_text_candidate()`) |
| `pipeline/unboxed_grouping.py` | 텍스트 기반 처리 대상 TG 선별(효과음·noise 판정)과 인접 TG 묶기 (`cluster_adjacent_text_groups()`) |
| `pipeline/bubble_text_filters.py` | 말풍선 후보 판정용 텍스트 필터 (금지 문자열, symbol-only, 단독 효과음 등) |
| `pipeline/text_style_metrics.py` | TextFragment 기준 글꼴 스타일 지표와 페이지 기준선 계산 |
| `pipeline/run_masked_vis.py` | 경계 기반 + 텍스트 기반 통합 마스킹 시각화. `dialogue_extractor`가 텍스트 기반 추출 헬퍼(`_extract_with_lane_retry` 등)를 import한다 |
| `pipeline/bubble_candidate_visualizer.py` | 말풍선 후보 검토 시각화 `*_bubble_vis.jpg` 생성 (`render_candidate_review_vis()`) |
| `pipeline/geometry.py` | `as_rect()`, `union_rect()` 사각형 좌표 유틸 |

### `pipeline/white_bubble_rescue.py`

말풍선으로 잡히지 않아 텍스트 기반으로 넘어가려는 영역에서 글자 획만 걷어 내고, 흰 바탕이 테두리로 막혀 있는지 모양으로 다시 확인한다(`find_white_bubble`). 모델은 쓰지 않는다. `bubble_detector._rescue_white_bubbles`가 유효성 확정 뒤에 부르고, 되살린 영역은 이어지는 모양 split이 말풍선별로 나눈다. 톤 바탕, 글자를 두른 흰 테두리, 그림 사이의 빈 곳은 텍스트 기반으로 남긴다.

### `pipeline/flood_split.py`

같은 flood region을 공유하는 Anchor Text Group을 독립 region으로 나눌지 판단한다.

- `collect_inflection_candidates(mask, anchor_centers, min_defect_depth, anchor_rects)`: convexity defect pair 전체를 평가해 후보 목록 반환. `anchor_rects` 지정 시 split line이 anchor center로부터 `min(bbox_w, bbox_h) * 0.25` 이상 떨어져야 유효 (`bboxes_clear` 플래그). 메인 로직과 시각화 공유.
- `split_mask_by_inflection_line(mask, anchor_ids, anchor_centers, anchor_rects)`: `collect_inflection_candidates` 결과로 split line 선택. ATG가 선 양쪽에 갈리고 각 sub-mask 안에 center가 포함되어야 수락. 계산은 mask·anchor를 담는 영역(+8px)만 잘라서 하고 결과 좌표를 페이지로 되돌린다(`_split_crop_box`, `_uncrop_split_item`). 후보마다 페이지 전체 크기 배열을 만들던 때는 무거운 페이지에서 Step 3 시간의 85%를 썼다. geometry fallback의 최소 분할 면적은 `image_area`로 페이지 면적 기준을 유지한다.
- `split_mask_by_erosion_components(mask, anchor_ids, anchor_centers)`: inflection 실패 후 점진적 erosion으로 CC가 분리될 때까지 침식 후 Voronoi 할당. `all_anchor_rects_are_disjoint` 통과 시에만 호출 (bbox 겹침 있는 anchor는 erosion split 시 Voronoi 오배정 위험).
- `split_mask_by_shape(mask, line_rects)`: 글자 묶음 수를 조건으로 쓰지 않고, 오목한 두 점을 이은 선으로 갈랐을 때 양쪽이 볼록해지는지로 맞붙은 말풍선을 나눈다. 오목한 점은 `_concave_points`가 찾으며, 껍질 변마다 가장 깊은 점을 찾고 그 양옆 구간을 한 번 더 살펴 세 개가 나란히 붙은 말풍선도 나눈다. 글자 줄은 선이 글자를 자르지 않는지와 양쪽에 글이 있는지 확인하는 데만 쓴다. `bubble_detector._split_region_by_shape()`가 앞의 분할이 모두 실패했거나 묶음이 1개일 때 부른다.
- `all_anchor_rects_are_disjoint(anchor_rects)`: anchor bbox가 모두 비겹침인지 확인 — erosion split 사전 조건.
- `_line_segment_intersects_rect(p1, p2, rect)`: Liang-Barsky 알고리즘으로 선분-직사각형 교차 판단.

### `pipeline/vis/visualize_inflection_candidates.py`

`pipeline.flood_split.collect_inflection_candidates()`를 사용해 shared flood split 후보를 시각화한다.

- 출력: `proof/overlay-branch/_debug/inflection_lines/`
- 기존 proof/src wrapper는 제거됐고 이 모듈을 직접 사용한다.

### `pipeline/experimental/inpaint_candidate.py`, `clone_stamp.py`

승격 후보 실험 모듈이다.

- `inpaint_candidate.py`: flood 실패 후보에 TELEA inpaint를 적용하는 실험 모듈(입력 `proof/json/{num}_flood_vis.json`, 출력 `proof/inpaint/`).
- `clone_stamp.py`: 마스크 영역을 생성 대신 같은 이미지의 다른 위치 픽셀로 복사해 채우는 클론 스탬프 실험 모듈.

### `pipeline/paths.py`, `project_paths.py`, `source_library.py`

- `paths.py`: 데이터 홈(`~/ComicTranslator`, `COMIC_TRANSLATOR_HOME` 오버라이드)과 프로젝트·캐시·모델·내보내기 경로 정의 ([저장 위치 안내](STORAGE_LAYOUT.md)).
- `project_paths.py`: 프로젝트 JSON 경로를 상대 경로로 저장하고 실행 시 절대 경로로 복원(구 절대 경로 호환).
- `source_library.py`: 원본 폴더 직접 참조, 분할 소유 입력 관리, 기기별 해시 기반 원본 재연결 미리보기·적용 ([입력 원본 안내](INPUT_SOURCES.md)).

### `pipeline/gemini_ocr_translate_v5.py`

OCR, 번역, Text Group 매칭을 한 번에 수행하고 integrated JSON을 생성한다.

- 표준 입력: `--ocr-sheet-image`(indexed OCR sheet) + `--ocr-sheet-json`(`*_regions.json`) + `*_text_groups.json`. OCR sheet가 없을 때만 원본 이미지 + CV cluster 힌트 경로로 fallback한다.
- `--model`로 모델을 고른다. `gpt-*`는 OpenAI Responses API, `gemini-*`는 Gemini `generate_content`로 보낸다(`resolve_provider`). 선택지는 `gpt-6.1-terra`(기본)·`gpt-6.1-sol`·`gpt-6-luna`·`gemini-3.8-flash`·`gemini-3.5-flash-lite`이고, UI 노출 목록은 `SUPPORTED_OCR_MODELS`, 기본값은 `MODEL_NAME`이다. Gemini는 `GEMINI_API_KEY`가 있어야 하며 thinking low·이미지 해상도 medium(`GEMINI_MEDIA_RESOLUTION`)으로 호출한다.
- OCR 직후 `font_style_analyzer.update_integrated_render_hints()`로 render_hint를 보정한다.
- 출력: `*_integrated.json`
- 출력 구조: `clusters`, `unmatched_clusters`, `model`, `ocr_source`, `region_ref_scheme`. 번역을 끝내 받지 못한 region이 있으면 `missing_region_ids`도 쓴다. `regions` 배열은 없다. `clusters[]`는 R 영역(또는 한 R 안의 문장 하나)당 하나인 번역 단위이고, `source_region_id`로 `regions.json`의 `regions[].region_id`에 연결된다. 구조 비교표는 `AGENTS.md`의 "JSON 최상위 구조"를 본다.
- 부분 성공 보존: chunk 응답은 region 단위로 검증한다(`collect_valid_ocr_regions`). 통과한 region은 보관하고, 다음 시도(최대 3회)에는 실패한 region만 담은 시트(`*_chunk_NN_retryK.jpg`)를 다시 보낸다. 끝까지 실패한 region은 `missing_region_ids`로 남기고 페이지는 성공 처리한다. 렌더는 누락 region을 원본으로 두므로 편집기에서 직접 번역을 넣는다. region을 하나도 받지 못하면(API 키·네트워크 오류) 페이지를 실패로 둔다.
- 각 항목은 `sentence_id`, `text`, `text_translated`, `matched_cluster`, `matched_cluster_details`, `bounding_rect`, `location`, `source_region_id`, render_hint 관련 필드를 포함한다.

### `pipeline/font_style_analyzer.py`

indexed sheet crop의 획두께·ink density를 재서 OpenAI가 준 `render_hint_raw`를 `render_hint_final`로 보정한다. 진입점은 `update_integrated_render_hints()`이고, 단독 CLI로 OCR 없이 render_hint만 다시 계산할 수 있다.

### `pipeline/pipeline_runner.py`

기본 폰트(`DEFAULT_FONT`)는 기본 폰트 세트의 Normal인 `KpDotumT-Light.ttf`이고, 파일이 없으면 Medium, 에스코어, Freesentation 순서로 찾는다.

5단계 파이프라인 실행 엔진이다.

- `run_single_image()`: 1장 처리. 각 단계를 `python -m pipeline.*` subprocess로 순차 실행하며 중간 파일 캐시를 활용한다. `stop_after="extract"`/`"pre_ocr"`면 Step 3에서 멈추고, 이때는 final 이미지가 있어도 Step 1-3 산출물을 다시 확인한다. `"text_groups"`면 Step 2(글자 묶음)에서 멈춘다. 영역을 가이던스로 확정하는 일괄 처리(`scripts/series_batch.py`)가 분석의 Step 3(LaMa 지우기) 중복을 피하려고 쓰며, `/api/guidance`가 영역 확정 뒤에 Step 3를 돌린다.
- `run_batch_images()`: 이미지별 `run_single_image()`를 ThreadPoolExecutor로 병렬 실행한다. Step 1도 이미지 단위로 호출한다.
- 어느 단계든 subprocess가 실패하면(`PipelineError`) 그 이미지는 실패로 끝난다.
- Step 4는 Step 3 산출물(`regions.json`, indexed sheet, `text_groups.json`)이 `integrated.json`보다 새로우면 다시 만든다.
- Step 5에는 `--regions_json`과 `--original_image`를 넘긴다.
- `stream_subprocess(cmd, timeout, on_line)`: 출력을 reader thread로 줄 단위로 읽어 `on_line`에 넘기고 `(returncode, 출력 줄)`을 반환한다. 출력이 멈춰도 timeout이 지켜지며, 넘기면 프로세스를 종료하고 `subprocess.TimeoutExpired`를 던진다. 자식 환경에는 `PYTHONUNBUFFERED=1`, `PYTHONIOENCODING=utf-8`, 저장소 루트를 앞에 둔 `PYTHONPATH`를 넣는다(`_subprocess_env()`). `app.py`도 이 함수를 쓴다.

### `pipeline/manual_guidance.py`

편집기 guidance(TG off/split 등)를 원본 TG에 적용해 Step 3용 유효 TG를 만든다(`build_effective_text_groups()`). 원본 OCR/TG 산출물은 건드리지 않는다. `write_json()`은 임시 파일에 쓴 뒤 `os.replace`로 교체하는 atomic 쓰기이고, Windows에서 교체가 잠시 거부되면 몇 번 재시도한다.

### `pipeline/input_preprocessor.py`

`run_pipeline.py`가 실행 전에 입력을 정리한다. `prepare_pipeline_inputs()`가 가로/세로 비율이 기준(기본 1.25) 이상인 2페이지 spread를 오른쪽→왼쪽 읽기 순서로 나눈다(`split_landscape_page()`).

### `pipeline/openai_image_redraw.py`

렌더링을 건너뛴 페이지(표지·컬러 일러스트 등)를 이미지 모델로 번역 이미지로 다시 만든다(`redraw_image_with_openai()`). `app.py`의 export 단계 "generate missing" 경로에서 쓴다. 이미지 모델이 `gemini-*`이면 `gemini_image.edit_image()`로 보내고(size 설정은 쓰지 않고 원본 크기로 맞춘다), 번역·레이아웃 가이드 모델이 `gemini-*`이면 가이드도 Gemini로 뽑는다. 가이드에 해적판 사이트 워터마크 이름이 들어가면 Gemini 이미지 생성이 안전 필터로 막혀(400, 과금 없음) 가이드 프롬프트에서 워터마크·사이트명 언급을 뺀다(2026-10-21 실측). 같은 페이지 실측: low(1K) 17〜24초·약 5.2센트, 세로쓰기가 남고 이름 표기가 가이드와 어긋남. medium(2K) 32초·약 8.5센트, 대부분 가로쓰기로 정리되어 품질이 낫다. 편집기는 OCR·번역 모델 제공자에 맞춰 두 모델 입력란을 자동으로 바꾼다.

### `pipeline/source_font_size.py`

원본 글자 크기(글줄 폭·높이)를 영역 anchor별로 구해 번역문 글자 크기 상한(`SOURCE_FONT_SCALE`=1.1배)을 정합니다. `render_text_overlay.py`가 flood_info에 `source_glyph_px`로 붙여 자동 배치 상한으로 씁니다. 효과음처럼 페이지 대사보다 2배 넘게 큰 글자는 제외합니다. 테스트는 `tests/test_source_font_size.py`입니다.

### `pipeline/render_text_overlay.py`

마스킹된 이미지 위에 한국어 번역문을 렌더링한다.

- DP 기반 최적 줄바꿈(`wrap_tokens`)으로 토큰 단위 분배. 같은 시작점에서 줄 폭이 한도를 넘으면 더 긴 후보는 재지 않는다.
- 토큰화(`tokenize`)는 단일 dash도 토큰으로 남기고, 공백 없이 붙은 dash는 앞 단어에 붙인다.
- aspect-ratio 3단계(tall/wide/square) 기반 inner padding(`inner_rect_for`)
- split 버블 폰트 균일화: 같은 flood region에서 나뉜 버블은 그룹 최솟값의 120%를 상한으로 맞춘다(`prepare_page_layouts` 2nd pass)
- 표준 경로는 `--regions_json`을 `build_flood_info_from_regions_json`, `build_shared_flood_groups_from_regions_json`으로 읽어 bbox·safe rect를 고른다. `--flood_vis_json`(`build_flood_info_by_anchor`, `build_shared_flood_groups`)은 선택 입력으로 남아 있다.
- 확정한 배경 복원 패치(AI 글자 지우기 포함)는 `--restore-state`(`state.json`)로 받아 렌더 직전 마스크 안쪽에만 합성한다(`background_restore.apply_restore_patches`).
- 구버전: `archive/render_text_overlay_legacy.py`

### `pipeline/lama_worker.py`

상주 서버용 LaMa 작업 프로세스다. 서버 프로세스 안에서 LaMa(torch·MPS)를 돌리면 입력 크기가 바뀔 때마다 작업 메모리가 쌓이고, 모델을 내려도 malloc이 쥔 조각은 운영체제로 돌아가지 않았다(`docs/BATCH_MEMORY_GROWTH_NOTES.md`). 그래서 모델을 별도 프로세스에 올리고, 끝낼 때 프로세스째 메모리를 돌려준다.

- `LamaWorkerClient`: `lama(image, mask) -> PIL.Image`로 부르는 대리 객체. 처음 호출할 때 `python -m pipeline.lama_worker`를 띄우고, 표준 입출력으로 길이+pickle 프레임을 주고받는다. 호출은 잠금으로 하나씩 처리한다. 작업 프로세스가 죽으면 다음 호출에서 새로 띄운다.
- 수명: 한 프로젝트를 작업하는 동안 유지한다. 프로젝트 홈으로 나갈 때(`POST /api/lama/release`, 다른 작업이 없을 때만) 또는 마지막 호출 뒤 `LAMA_IDLE_RELEASE_SEC`(기본 3600초, 최소 60초) 동안 쓰지 않으면 끝낸다(감시 스레드 `lama-idle`). 서버가 끝나거나 재시작(`execv`)하면 입력이 닫혀 작업 프로세스도 끝난다.
- `shared_client()`·`release_shared()`·`shared_status()`: 서버 전체가 함께 쓰는 인스턴스. 테스트는 `tests/test_lama_worker.py`(가짜 모델 명령 주입)와, `create_app()` 등록이 다음 테스트로 새지 않게 되돌리는 `tests/conftest.py`.
- 결과는 프로세스 안 직접 실행과 같다(합성 20장 마스킹 결과 최대 픽셀 차 0, Linux CPU 확인).

### `pipeline/live_text.py`

글자 입히기에서 글을 고치는 동안 그 박스만 최종 렌더러로 그려 돌려준다. 브라우저가 흉내 낸 글자는 말줄임표·외곽선·회전이 완성본과 달랐기 때문이다. 렌더러는 전역값을 써서 한 번에 한 장만 그리므로, 자동 저장의 쪽 전체 렌더에 막히지 않게 별도 프로세스(`python -m pipeline.live_text`)에서 그린다. 통신과 수명은 `LamaWorkerClient`를 물려받고 모델은 올리지 않는다.

- `render(job)`: `prepare_page_layouts(only=...)`로 고치는 박스와 같은 말풍선에서 갈라진 형제만 배치한다. 글자 크기가 아직 자동이면 쪽 전체를 배치한다. 투명 PNG, 쪽 좌표, 회전 중심과 커서 자리(`horizontal_carets`, `vertical_carets`)를 돌려준다.
- 호출: `POST /api/overlay/live-text`(`routers/final.py`). 테스트는 `tests/test_live_text.py`(완성본과 픽셀 비교).

### `pipeline/background_restore.py`

배경 복원 엔진이다(`app.py`의 `/api/restore/*`). 편집기의 배경 복원 탭(`RestorePanel.jsx`)은 제거됐고, 지금은 AI 글자 지우기의 패치 저장·합성이 이 엔진을 쓴다. 엔진은 LaMa 하나다. FLUX.1 Fill(MFLUX)을 시험했지만 어두운 배경·투명 말풍선에서도 LaMa보다 결과가 나쁘고 영역당 수 분이 걸려 제거했다.

- 문맥 영역(`context_rect`)과 제거 마스크를 분리한다. 모델에는 문맥 영역을 잘라 넘기고, 바꾸는 것은 마스크 픽셀뿐이다(`composite_inside_mask`). 마스크 바깥 픽셀이 하나라도 바뀌면 결과를 버린다(`changed_pixels_outside_mask`).
- 처리 해상도는 긴 변 512/768/원본 중 고르며 기본은 원본이다. 16의 배수 패딩과 역변환은 `prepare_model_input`/`restore_from_model_output`이 맡고, 이진 마스크는 최근접 보간만 쓴다.
- 자동 마스크(`build_text_stroke_mask`)는 `regions.json`의 텍스트 기반 영역과 CV 단어 bbox를 seed로 글자 획만 고른다.
- 확정 패치는 세션 작업 폴더의 `restore/<이미지>/`에 무손실(WebP, 예전 것은 PNG)로 저장해 페이지 JPEG를 다시 저장하지 않는다.
- 확정 패치를 얹은 미리보기 `restore/<이미지>/preview.webp`는 페이지 레코드의 `restore_preview_url`로 나가고, 영역 분석 탭 "마스크" 미리보기가 masked.jpg 대신 이것을 보여 준다.

### `pipeline/ai_text_erase.py`

LaMa·Telea 지우기 결과가 아쉬운 페이지를 이미지 편집 모델(`gpt-image-2.5-sunburst`, quality medium)로 통째로 보내 글자만 지운 배경을 받는다. 번역 글자는 오버레이가 따로 얹는다.

- 모델은 16의 배수 크기만 받는다. 비율을 바꿔 늘이면 그림이 틀어지므로 원본 오른쪽·아래를 가장자리 픽셀로 덧대 보내고, 받은 뒤 잘라 원본 크기로 되돌린다(`padded_size`). 응답 크기가 요청과 다르면 쓰지 않는다. 최소 픽셀 수(655,360) 미만 페이지는 보내기 전에 거절한다.
- 결과는 배경 복원 작업과 같은 형식(`crop_after`, 전부 255인 `crop_mask.png`, `context_rect`=페이지 전체)으로 남겨 기존 확정 흐름이 페이지 전체 패치로 저장한다. Step 3를 다시 돌려도 패치는 유지되고, 영역·OCR 시트는 원본에서 만든 기존 것을 쓴다.
- 실측(2026-10-20·21, medium): 1350×1920 약 24초·2.7센트, 960×1080 약 20〜23초·2.1센트. 메타에 토큰 수와 추정 비용(입력 $8, 출력 $30 / 100만 토큰)을 남긴다.
- `model`이 `gemini-*`이면 `gemini_image.edit_image()`로 보낸다. 앱은 이번 요청의 `engine`, 프로젝트 설정(`image_routes`), 기본 경로 순으로 모델을 고른다(`image_routes.model_for`). 기본 경로일 때만 실패 뒤 대체 경로로 넘어가고, 지우기의 대체 모델은 `gemini_image.image_model_for`가 정한다.

### `pipeline/sfx_locator.py`

Cloud Vision이 못 잡는 그림 위 효과음 글자의 위치를 찾는 일회성 요청의 계산부다(`POST /api/sfx/locate`). 쪽마다 사용자가 요청할 때만 쓰며 분석 흐름에는 들어 있지 않다.

- 쪽 이미지를 긴 변 1600px로 줄여 `_run_model_json`(OpenAI·Gemini·Vertex 공통 분기)으로 보낸다. 응답은 `{"items": [{"text", "box": [x1,y1,x2,y2]}]}`(0-1000 좌표)다.
- 모델 박스는 효과음 일부(꺾인 획과 사선)만 감싸는 경향이 있어 사방으로 12%(최소 14px) 넓혀 쪽 픽셀 사각형으로 만든다(`items_to_candidates`). 너무 작은 박스, 좌표가 잘못된 항목, 이미 영역과 50% 이상 겹치는 후보는 뺀다.
- **2단계 다듬기(`refine_rect`)**: 박스마다 둘레를 60% 넓게 잘라 확대한 크롭을 보내 효과음 전체 범위를 다시 묻는다(호출이 박스 수만큼 늘며 5초 안팎). 범위가 커졌으면 그 박스로 한 번 더 묻는다. 1차 박스가 위쪽만 잡았을 때 실측 [1485,1570,250,150]→[1490,1573,236,236], 아래쪽만 잡았을 때 [1348,1654,457,313]→[1481,1573,245,408]로 실제 범위(약 x 1485-1735, y 1575-1975)에 맞았다. 다듬기가 실패하면 1차 박스를 쓰고, 최종 범위는 사용자가 영역 크기 조절로 맞춘다.
- 실측(2026-11-09, 006 왼쪽 면): 입력 1,234토큰·출력 35토큰, "グッ"의 읽기는 정확했고 박스는 일부만 감쌌다.

### `pipeline/final_edits.py`

- AI 통번역이 적용된 쪽에서 효과음 다시 그리기를 하면(`POST /api/restore/ai-erase`의 `target=final`, `areas` 필수) 원본 대신 통번역 이미지에서 크롭하고, 감싼 사각형 안쪽만 최종 출력에 얹는다. 배경 복원 패치와 마스크는 건드리지 않는다. 걸친 말풍선은 빼되, 사각형의 절반 이상이 말풍선 안이면 그대로 바꾼다.
- 저장 위치는 `work/final_edits/<쪽>/`이다. `base-*.jpg`가 손대기 전 통번역 이미지이고, 최종 출력은 매번 이 바탕에서 새로 합성해 JPEG 손상이 쌓이지 않는다. 모두 되돌리면 바탕 파일이 그대로 돌아온다.
- 저장한 뒤 최종 출력이 다른 이유로 바뀌면(해시 불일치) 이전 조각은 무시한다. 그리는 동안 바뀌었으면 작업을 실패로 끝내고 적용하지 않는다.
- 적용된 곳은 `/api/restore/info`의 `final_patches`로 보고, `/api/restore/patch/remove`에 조각 id나 작업 id를 주어 되돌린다.

### `pipeline/ai_erase_region.py`

AI 지우기를 쪽 전체가 아니라 영역 하나에만 쓰는 영역 모드의 계산부다(`POST /api/restore/ai-erase`의 `region_id`).

- 선택한 영역을 감싸되 모델 최소 크기(약 70만 화소)와 비율 한도(2.8)를 맞춘 크롭만 보낸다(`context_rect`). 받은 결과는 영역 사각형 안의 글자 획 주변에만 합성한다(`region_patch_mask`). 평평한 배경에서 지운 사각형의 색 차이가 비치지 않게 하려는 것이다.
- 확정한 패치에는 `region_id`, `region_ref`, `region_rect`를 남긴다. 같은 `region_ref`를 다시 지워 확정하면 그 영역의 이전 패치만 교체한다(`accept_restore_job`).
- 분석을 다시 적용할 때 AI를 부르지 않고, 영역이 없어져도 AI 그림은 지우지 않는다(묶음 조각의 적용 범위만 맞춘다, `sync_page_patches_with_regions`). 손으로 메운 고정 조각(`fixed`)은 정리하지 않고, 나중에 사람이 편집한 자리에서만 비킨다(`yield_fixed_fills`). 머리글 제목과 사이트 워터마크 패치(`is_page_fixture`, 작업 이름 끝이 `_ai-erase_title`·`_ai-erase_sitemark`)는 대사 영역과 짝이 없으므로 정리하지도 자르지도 않는다. `sfx_draw.py`가 앱이 놓친 손글씨 문장을 지운 패치(`fixed: true`)도 같다. 그 한국어는 `free:901`부터의 자유 글상자(손글씨, 흰 외곽선, 낱말 단위 줄 나눔)로 들어간다. AI가 그린 글씨(`redraw_text`) 위에 사람이 텍스트 기반 영역을 새로 잡으면 그 패치를 끄고(`enabled: false`, `yielded_to`) 숨겨 둔 앱 글자를 다시 보이며, 영역을 지우면 되돌린다(`yield_to_new_regions`, `swap_hidden_text_for_yielded`). `sfx_draw.py`로 추가로 그릴 때 글씨 자리의 둘레에서는 먼저 그린 효과음을 남긴다(`drawn_elsewhere`, `keep_other_patches`).
- 층 순서는 원본 → 바닥 그림(AI가 그린 글씨, 고정 보정, 머리글·워터마크) → 앱 파이프라인이다. 사람이 직접 그린 영역에서는 바닥 그림이 비키고(`yield_fixed_fills`, `yield_to_new_regions`), 작업 스크립트의 글상자(free:71부터)는 그 영역으로 옮겨진다(`fold_tool_boxes`). 번역이 없는 영역은 `apply_restore_patches(baseline_only=True)`로 만든 바닥 그림을 보여 준다.
- 층 순서는 원본 → 앱이 지운 바탕 → AI 그림 → 앱 글자다(사용자와 합의). 바탕과 글자는 R 영역 하나에 묶여 있어, 영역이나 글상자를 지우면 함께 사라지고 AI 그림이 나온다. AI 그림까지 지워야 원본이 나온다. 살아 있는 영역 자리에는 AI 그림을 얹지 않고 보관만 하며, 경계선 위에 걸친 효과음 획(`ink_png`)만 예외다(`apply_restore_patches`, `is_own_layer`, PSD의 `_build_restore_patches_rgba`). AI 그림은 영역 분석 탭의 원본에서 파란 점선 박스를 골라 Delete로 지우고 Ctrl+Z로 되살린다(`frontend/src/aiDrawings.js`, `patch/remove`·`patch/undo-remove`). `sfx_draw.py`는 그림을 넣을 때 그 자리의 영역을 지운다(`give_regions_to_drawing`). 쪽의 글자를 한 번에 지운 묶음 조각(`region_rect`도 `scope`도 없음)은 지금 있는 영역만 따른다.
- 실측(2026-11-08, gpt-image medium): 크롭 825×875 약 17초·2.0센트, 802×944 약 19초·1.8센트.
- 직접 지정한 효과음(`scope=area`)은 배경 층이다. 합성할 때 경계 기반 영역의 말풍선 다각형(외곽선까지 긴 변의 0.4%만큼 넓힘)은 건드리지 않아 말풍선이 그 위에 남는다(`pipeline/background_restore.py`의 `bubble_shapes`, `bubbles_over_redraw`). 미리보기·최종 출력·PSD가 같은 규칙을 쓴다. 텍스트 기반 영역과 분석하지 않은 쪽의 말풍선은 모양을 몰라 보호하지 않는다. 여러 효과음은 `areas_redraw_prompt`가 번호별 위치와 글을 짝지어 한 번에 지시한다.
- 효과음 다시 그리기(`redraw_prompt`, `spread_rect`)는 글자 획이 아니라 좌우를 넓힌 영역 전체를 합성한다. 넓힌 사각형은 패치의 `pending_sfx_rects`로 남겨 렌더 때 영역 밖이라고 잘리지 않게 한다. 실측(2026-12-22, 7권 30쪽 큰 붓글씨 「ギ」→「깅」, 크롭 740×980): Vertex NB3 29초·약 7센트로 글자와 흰 테두리 화풍이 맞았고, Codex는 58초·API 비용 없이 쌍기역이 들어간 다른 글자를 그렸다. 「ギ」와 떨어진 「ン」 두 영역을 묶어 제안받은 「챙」(채는 ギ 자리, 받침 ㅇ은 ン 자리)으로 다시 그렸을 때는 NB3(33초·약 8센트)는 정확했고(ㅊ 윗획은 붓글씨식 대각선 삐침), Codex(71초)는 받침 ㅇ을 납작한 타원으로 그려 「채ㅡ」처럼 읽혔다. 프롬프트에 자모 판독성 지시(ㅇ은 둥근 고리 유지)를 넣은 뒤에는 둘 다 정확했다(NB3 53초·약 10센트, Codex 75초). 세 번 모두 맞은 NB3를 다시 그리기 기본으로 둔다. Codex는 한 번에 Plus 요금제 5시간 사용량의 약 1-2%를 쓴다(사용자 확인).

### `pipeline/gemini_image.py`

OCR·번역 모델로 Gemini를 고른 세션의 이미지 작업(글자 지우기·통번역 재생성)을 `gemini-nano-banana-2.1`(Nano Banana 2.1, Interactions API)로 보낸다.

- 이 모델은 픽셀 크기를 받지 않고 비율 프리셋(`aspect_ratio`)과 해상도 등급(`image_size` 1K/2K/4K)만 받는다. quality low/medium/high를 1K/2K/4K로 옮긴다.
- 원본 오른쪽·아래를 덧댈 픽셀이 가장 적은 비율 프리셋까지 덧대 보내고(`fit_aspect_ratio`, 1350×1920은 2:3으로 1350×2025), 받은 이미지를 같은 배율로 덧댄 크기에 맞춘 뒤 잘라 원본 크기로 되돌린다. 응답 비율이 요청과 다르면 쓰지 않는다.
- 응답 형식은 `image/jpeg`만 받는다. SDK 자동 재시도는 이중 과금을 막으려고 끈다.
- 단가(2026-10-21 공식 가격표): 입력 $1.50, 출력 이미지 $30 / 100만 토큰. 장당 1K $0.0336, 2K $0.0504, 4K $0.113. 실측(2026-10-21, medium=2K): 960×1080 → 4:5로 960×1200 요청, 응답 1856×2304, 31.5초, 입력 1,211 / 출력 2,068 / 생각 1,213 토큰(약 7.3센트). 생각 토큰이 붙어 장당 가격표($0.0504)보다 비싸다. 원본과의 어긋남은 1px 이내. low(1K)는 24초·약 5.2센트이고 반투명 말풍선 안쪽 복원이 medium보다 부정확했다(기모노 띠를 분홍으로 채움).

### 보관·폐기된 pipeline 모듈

| 구 파일 | 현재 위치 | 대체 |
| --- | --- | --- |
| `floodfill_anchor_probe.py` | `pipeline/archive/` | `bubble_detector.py` |
| `apply_masking.py` | `pipeline/archive/` | 마스킹은 Step 3 `dialogue_extractor.py`가 `*_masked.jpg`로 직접 만든다 |
| `difficulty_scorer.py` | `pipeline/archive/` | 없음 (파이프라인 미연결, `main.py` 전용) |
| `gemini_image_redraw.py` | `pipeline/archive/` | `openai_image_redraw.py` |
| `text_group_builder.py` | `archive/experiment/src/` | `text_group_builder_v2.py` |
| `cluster_cv_v5.py` | `archive/` | `text_group_builder_v2.py` |

## Box 병합 책임 구분

| 문제 유형 | 우선 확인 파일 |
| --- | --- |
| Text Fragment가 Text Line으로 잘못 묶임 | `pipeline/text_group_builder_v2.py` |
| 여러 Text Line이 Text Group으로 잘못 묶임 | `pipeline/text_group_builder_v2.py` |
| OpenAI가 Text Group id를 잘못 매칭함 | `pipeline/gemini_ocr_translate_v5.py` |
| union bbox가 너무 크거나 작음 | `pipeline/gemini_ocr_translate_v5.py`, `pipeline/render_text_overlay.py` |
| 마스킹이 말풍선 경계를 침범함 | `pipeline/dialogue_extractor.py`, `pipeline/bubble_detector.py` |
| 텍스트 기반 글자 지우기가 이상함 | `pipeline/dialogue_extractor.py`, `pipeline/unboxed_text_detector.py` |
| 번역 텍스트가 영역에 맞지 않음 | `pipeline/render_text_overlay.py` (safe rect는 `pipeline/dialogue_extractor.py`) |
| flood가 배경으로 샘 / region 분류 오류 | `pipeline/bubble_detector.py`, `pipeline/edge_barrier_flood_rescue.py` |

## 검증 명령

```bash
.venv/bin/python -m compileall -q app.py run_pipeline.py scripts/run_debug_pipeline.py scripts/visualize_debug.py pipeline batch
.venv/bin/python -m pytest -q    # pytest.ini가 tests/만 수집한다
```

작품 메모 버튼은 프로젝트명 옆에 있다. 메모는 `~/ComicTranslator/glossaries/{work_id}.json`(format `work-memo-v1`)에 작품별로 저장하고, 프로젝트는 `work/glossary_binding.json`으로 연결한다. 연결 전 프로젝트는 앞쪽 페이지 CV에서 메모 원문 표기를 세어 후보를 내고, 확실한 1개면 편집기가 자동 연결한다. 이전 형식 파일은 처음 읽을 때 인물·용어 표로 옮기고 원본을 `.legacy.json`으로 남긴다. URL 초안은 `pipeline/work_sources.py`로 본문 한 개를 읽어 OpenAI에 한 번 보낸다. 유료 검색은 호출하지 않는다.

## 이미지 생성 권장과 후보 등록 (2026-10-20)

`pipeline/image_generation_bridge.py`는 원본·번역·용어집 revision을 묶어 생성 요청과 미검토 결과를 보관한다. `scripts/run_editor_mcp.py`에 권장·요청·등록 도구가 있고, `app.py`의 읽기 API와 `frontend/src/ImageGenerationPanel.jsx`가 원본/후보 비교를 제공한다. 모델 호출은 호스트 내장 도구가 담당하며 최종 출력은 변경하지 않는다. [기록](IMAGE_GENERATION_REVIEW.md).

분석 캔버스의 TG/Region 번호 배치는 `frontend/src/canvasLabels.js`가 화면 좌표에서 계산한다. `frontend/src/EditorCanvas.jsx`는 승격 TG 번호 중복을 줄이고 여백 목록·연한 번호를 그린다. 데이터 ID나 좌표는 변경하지 않는다.

수동 자동 Region 제외는 `pipeline/dialogue_extractor.py`의 `_suppressed_text_group_ids`가 텍스트 기반 fallback까지 반영한다. `frontend/src/regionExclusion.js`는 적용 전후 표시를 구분하고 `app.py`는 제외 처리 버전이 없는 옛 guidance 결과 캐시의 재사용을 막는다.

페이지 전체 처리 제외: `app.py`의 /api/page-processing과 page_processing_excluded가 work/page_policy의 프로젝트별 상태를 읽는다. 분석·번역·생성·ZIP 내보내기에 반영하고 frontend의 제외/복원 버튼과 연결한다. `tests/test_page_processing.py`에서 원본 바이트 출력·복원·유료 호출 차단을 검사한다.

영역 분석 우클릭 메뉴는 `frontend/src/EditorCanvas.jsx`, 제외 미리보기는 `frontend/src/regionExclusion.js`, 선 아이콘은 `frontend/src/GuidanceToolIcon.jsx`가 담당한다. [도구 모음 검토·변경 기록](TOOLBAR_UX_REVIEW.md). 삭제·Undo는 UI만 갱신하고 Cmd/Ctrl+Enter에서 분석을 적용한다.


2026-10-20 UI 동기화: 페이지 분석 경로 전환: app.py의 /api/page-analysis-route는 work/page_policy에 standard/auto 선택을 저장한다. pipeline_runner.py는 standard 정책을 읽어 dialogue_extractor.py의 --force-standard에 연결한다. ImagePreview.jsx는 캐시 로드·실패/재시도를, ImageGenerationPanel.jsx와 App.jsx는 비교 영역의 등록 후보 표시와 전환 요청을 담당한다.

2026-10-20 편집 표시 동기화: frontend/src/regionTypes.js의 regionDetectionLabel은 두 처리 기준과 Edge 검출 경로를 읽어 선택 정보에 표시한다. EditorCanvas.jsx는 lib.js의 공통 파랑/초록/노랑 팔레트로 반투명 R을 그린다. CV 텍스트는 App.jsx가 선택 R의 유효 TG anchor에서 읽어 읽기 전용으로 표시하며 검출 JSON은 수정하지 않는다.

2026-10-20: EditorCanvas.jsx는 TG/R 독립 선택, 겹친 위치 순환, 선택 대상 D/Delete, 가이드 1회 입력 후 V 복귀를 처리한다. region_types.py와 regionTypes.js의 region_binding_key/regionBindingKey는 R 번호·TG anchor에 독립적인 범위/검출 경로 키이며 화자 저장과 새 정확한 R 제외에 사용한다. dialogue_extractor.py는 새 target_key 제외를 일반/수동/분할 R 및 수동 U 마스킹 전에 반영한다. 구 제외 JSON의 동작은 유지한다.

경로 통합(2026-10-20): 저장 위치는 `pipeline/paths.py`에서 정의하며 `COMIC_TRANSLATOR_HOME`으로 변경할 수 있습니다.

저장 경로(2026-10-20): 기본 데이터 홈은 `~/ComicTranslator`입니다. 프로젝트 JSON은 상대 경로를 저장하고, 읽을 때 기존 절대 경로와 `session.json`도 지원합니다.

저장 구조·이전·맥 미니 실행은 [저장 위치 안내](STORAGE_LAYOUT.md)를 참고합니다. 내보낸 zip 기본 위치는 데이터 홈의 exports입니다.

이전 후 검증(2026-10-21): 원본·등록 후보·편집 값은 보존되며 임시 분석 복사본도 프로젝트 상대 경로로 저장합니다. 검증 스크립트의 출력은 데이터 홈 legacy/proof_outputs에 둡니다.

2026-10-21: 기본·개발·선택 배치 의존성을 분리했습니다. LaMa 모델은 데이터 홈 cache/models에 두며 기존 Timestamp 프로젝트 ID와 가변 표시 이름을 구분합니다. [의존성 안내](DEPENDENCIES.md) 참고.

2026-10-21 원본 참조 전환: 일반 페이지의 input 별칭과 해시·페이지 ID를 유지하면서 원본 폴더를 직접 참조합니다. 분할·크롭은 프로젝트 소유이며 브라우저 업로드는 별도 보관합니다. R/TG·화자·기존 분석·생성 후보는 유지됩니다. 원본 재연결은 [입력 원본 안내](INPUT_SOURCES.md)를 따릅니다.

<!-- 변경 검토(2026-10-29): 준비 화면에서 열기·작업 흔적 기준(자동 분석 제외) 변경, 이 문서 내용 영향 없음 -->

<!-- 2026-10-29 review: app.py 번역 후 영역 변경 감지(ocr_stale) 추가, 이 문서 내용에는 영향 없음 -->

<!-- 2026-10-29 pipeline/region_refs.py 신설(소비처 연결 전) 반영 -->

<!-- 2026-10-29 review: region_refs.py 합침 메모 보관 반영 -->
<!-- 변경 검토(2026-10-30): 지우기 보정(custom_masks) 추가 -->
<!-- 변경 검토(2026-10-30): region_refs.py POLICY에 custom_mask 소비처와 resolve_instance_record 추가 -->

<!-- 2026-10-31 review: pipeline_runner.py stop_after="text_groups"·app.py /api/analyze stop_after 추가를 반영 -->

<!-- 2026-11-05 review: app.py 영역 분석 적용 뒤 final이 있던 페이지는 Overlay를 새 masked로 다시 렌더(rerender_final_after_analysis). 이 문서 내용 영향 없음 -->

<!-- 2026-11-05 review: render_text_overlay.py 글자를 직접 입력한 영역은 번역 조각이 없어도 원본 복원을 건너뜀. 이 문서 내용 영향 없음 -->

<!-- 2026-11-08 review: 쓰기 방향 자동 옵션 제거, layout writing_mode 기록과 첫 편집 때 방향 저장. 이 문서 내용 영향 없음 -->
<!-- 변경 검토(2026-11-12): 지우기 보정에 fill: "dots" 추가. Step 3(`_whiten_custom_masks`)은 흰칠과 regions.json `custom_masks_applied.dots_records` 보존만 하고, 렌더(`render_text_overlay`)가 `background_restore.apply_dots_corrections`로 LaMa·AI 패치가 얹힌 이미지를 주변 도트로 후보정함. -->
<!-- 변경 검토(2026-11-12): render_text_overlay.py에서 텍스트 기반 영역의 반투명 배경 박스(UNBOXED_*_BG_ALPHA, bg_alpha·bg_color 인자)를 제거함 -->
<!-- 변경 검토(2026-11-12): 주변 도트 후보정을 지우기 보정(M)의 fill 모드에서 신규 도구 "주변 채우기"(P)로 분리함. `POST /api/restore/dot-fill`(app.py `apply_dot_fill_patch`)이 지금 지우기 결과를 `background_restore.fill_dots_from_surroundings`로 채워 배경 복원 패치(engine `dot-fill`)로 저장하고, 렌더는 기존 `apply_restore_patches`가 합성함. 렌더 시점 `apply_dots_corrections`와 regions.json `dots_records`는 제거함. -->
<!-- 변경 검토(2026-11-12): 주변 채우기(P)에 Ctrl+Z 실행 취소·다시 실행 연결(App.jsx, 프런트 기록은 페이지별 메모리) -->
<!-- 변경 검토(2026-11-12): 주변 채우기 결과 반영 때 캔버스(EditorCanvas)와 비교 미리보기(ImagePreview)가 이전 이미지를 유지해 깜박임을 없앰 -->
