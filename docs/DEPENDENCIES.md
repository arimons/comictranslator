# Python 의존성과 모델 파일

2026-10-21 정리. 현재 실행 경로의 import와 설치 메타데이터를 대조했다. 동작 중인 버전을 고정했고 API 모델·번역 정책은 변경하지 않았다.
Python 3.11 / macOS Apple Silicon 환경에서 검증한다. 다른 플랫폼은 requirements.txt로 설치하고 해당 환경에서 검증한다.

| 파일 | 용도 |
|---|---|
| requirements.txt | FastAPI 편집기, MCP, REST Cloud Vision, OpenAI, Gemini(google-genai), CV·렌더, LaMa, 로컬 글자 검출(onnxruntime·pyclipper·shapely) |
| requirements-dev.txt | 기본 설치 + pytest·HTTP 테스트, 글꼴 파생본 생성(fonttools), 글꼴 획 깎기 `scripts/make_thin_font.py`(pyclipper·shapely) |
| batch/requirements.txt | 기본 설치 진입점. google-genai는 기본 requirements에 포함 |
| requirements-lock-macos-arm64-py311.txt | 정리한 실제 환경의 전체 설치 버전. 개발·선택 배치 포함 |

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# 개발 검증을 하는 기기
.venv/bin/python -m pip install -r requirements-dev.txt
# 별도 Google Batch 도구를 사용하는 경우에만
.venv/bin/python -m pip install -r batch/requirements.txt
.venv/bin/python -m pip check
```

기존 requirements의 google-cloud-vision은 실제 코드가 REST requests 방식이어서 제거했다.
OCR·번역은 OpenAI SDK(기본)와 google-genai(Gemini 선택 시)를 쓴다. 이미지 편집은 OpenAI SDK를 쓴다. Gemini는 `GEMINI_API_KEY`가 있을 때만 호출되고, SDK는 호출 시점에 불러온다.
`pipeline/gemini_image.py`(Nano Banana 이미지 편집)는 `google-genai`의 내부 속성(`_nextgen_client`)으로 재시도를 끄므로, 이 패키지는 `requirements.txt`의 고정 버전(2.6.0)을 올리지 않는다. 버전이 바뀌어 속성이 없으면 이미지 편집이 안내 오류로 멈춘다.
선택 배치 파일 업로드는 google-generativeai에서 google-genai의 client.files.upload로 변경하여 구형 SDK를 제거했다.
Gradio, pandas, Hugging Face 도구 및 그 전용 의존성도 현재 실행 그래프에 없어 로컬 .venv에서 제거했다.
직접 의존성 목록을 무차별 pip freeze 결과로 덮지 않고, 전체 freeze는 별도 플랫폼 잠금 파일로 관리한다.

## LaMa

LaMa를 유지하므로 torch, torchvision, simple-lama-inpainting은 필수다. 검증한 조합을 requirements에 명시한다.
wrapper 0.1.2가 Pillow<10 및 NumPy<2를 요구하여 해당 제한을 유지한다.
제약 근거: https://github.com/enesmsahin/simple-lama-inpainting/blob/main/pyproject.toml

모델은 패키지와 별개인 약 196MB의 big-lama.pt다. 기본 위치:

`~/ComicTranslator/cache/models/torch/hub/checkpoints/big-lama.pt`

기존 ~/.cache/torch의 모델은 위 위치로 복사하고 SHA-256 동일성을 확인했다. 기존 사본은 삭제하지 않았다.
첫 사용 시 pipeline/paths.py의 configure_model_cache가 TORCH_HOME을 데이터 홈으로 설정한다.
위 파일이 있으면 LAMA_MODEL로 사용하며, 사용자가 명시한 TORCH_HOME/LAMA_MODEL은 덮어쓰지 않는다.
모델이 없는 기기에서는 처음 사용할 때 wrapper가 다운로드한다. 맥 미니에 모델 파일도 복사하면 다운로드가 필요 없다.
이 모델 캐시는 cache/cv 및 cache/analysis와 별개다. 입력 cache/input은 프로젝트 원본 연결을 유지하므로 함부로 비우지 않는다.

## 글자 검출 모델 (comic-text-detector)

Cloud Vision을 쓰지 않고 글자 묶음을 찾는 로컬 검출기(`pipeline/ctd_text_detector.py`)는 onnxruntime으로 약 95MB의 ONNX 모델을 돌린다.
기본 위치는 `~/ComicTranslator/cache/models/ctd/comictextdetector.pt.onnx`이고, 환경변수 `CTD_MODEL_PATH`로 바꿀 수 있다.
onnxruntime·pyclipper·shapely는 numpy 1.26.4와 함께 도는 버전으로 고정했다.

## LaMa 실행 장치

LAMA_DEVICE는 자동 선택(cuda → mps → cpu)을 유지한다. GPU 초기화 실패 시 CPU로 전환하는 기존 동작도 유지한다.
시각적 복원 품질을 자동 판정하지 않는다. 이번 검증은 파일 동일성·모델 로딩·출력 크기·테스트 통과 여부만 확인한다.

## 인증

현재 Cloud Vision REST는 CLOUD_VISION_API_KEY, OpenAI는 OPENAI_API_KEY를 .env에서 읽는다.
선택 Google Batch에는 GEMINI_API_KEY가 필요하다. 값을 저장소나 로그에 출력하지 않는다.
google-credentials.json은 과거 구성 보존 파일이며 현재 REST 경로의 필수 입력은 아니다.
새 기기에서는 기존 .env의 경로 설정과 사용자 폰트가 유효한지 확인한다.

## 폴더 ID와 표시 이름

projects 아래 폴더 ID는 기존 timestamp ID를 유지한다. project.json의 project_name은 바뀔 수 있는 표시 이름이다.
작품명 변경 때문에 폴더명·다른 프로젝트 연결을 바꾸지 않는다. 기존 자동분할 프로젝트의 접미 ID도 그대로 유지한다.

<!-- 2026-10-22 dialogue_extractor.py(LaMa 고정) 변경 검토: 의존성·모델 파일 영향 없음 -->

<!-- 2026-10-28 app.py(분할 조각의 원본 CV 재사용)·dialogue_extractor.py(TG 없는 영역 분할선) 변경 검토: 이 문서 내용 영향 없음 -->

<!-- 2026-11-08 dialogue_extractor.py(줄무늬 지우기 엔진 추가, 새 의존성 없음: numpy·cv2) 변경 검토: 이 문서 내용 영향 없음 -->
<!-- 2026-10-28 dialogue_extractor.py(Telea 고정 추가) 변경 검토: 의존성 영향 없음 -->

<!-- 변경 검토(2026-10-29): dialogue_extractor 읽기 순서를 pipeline/reading_order.py로 분리(새 외부 의존성 없음, numpy만 사용), 이 문서 내용 영향 없음 -->

<!-- 2026-10-29 dialogue_extractor.py(텍스트 기반 영역 기본 엔진 LaMa) 변경 검토: 의존성 영향 없음 -->

<!-- 2026-10-29 dialogue_extractor.py(제외 영역 판정 순서) 변경 검토: 의존성 영향 없음 -->

<!-- 2026-10-29 edge_barrier_flood_rescue.py·dialogue_extractor.py(수동 Edge 마스크) 변경 검토: 의존성 영향 없음 -->

<!-- 2026-10-29 dialogue_extractor.py(수동 Edge 글자 픽셀 보강 범위) 변경 검토: 의존성 영향 없음 -->

<!-- 2026-10-29 dialogue_extractor.py(수동 Edge 글자 보강) 변경 검토: 의존성 영향 없음 -->

<!-- 2026-10-29 edge_barrier_flood_rescue.py·dialogue_extractor.py(수동 Edge 한계선, 자동 검출 캐시) 변경 검토: 의존성 영향 없음 -->

<!-- 2026-10-29 review: dialogue_extractor.py·gemini_ocr_translate_v5.py가 regions.json/integrated.json에 영역 참조 필드를 덧붙임. 기존 필드·파이프라인 구조·사용법 변경 없음 -->

<!-- 2026-10-29 review: dialogue_extractor.py 영역 제외·엔진 고정을 처리 인스턴스 참조로 판정, font_style_analyzer.py 번호 덮어쓰기 중단, 분석 탭 선택 유지. 사용법 변경 없음 -->

<!-- 2026-10-29 review: region_refs.py 구 regions.json 가이드 id 파생과 method: 약한 참조 처리. 이 문서 내용 영향 없음 -->

<!-- 2026-10-30 review: dialogue_extractor.py 수동 Edge 영역 마스크에서 윤곽(polygon) 저장, 편집기 R 번호 색·굵기 조정. 이 문서 내용 영향 없음 -->

<!-- 2026-10-30 dialogue_extractor.py(지우기 보정 합성) 변경 검토: 의존성 영향 없음 -->

<!-- 2026-10-30 dialogue_extractor.py(지우기 보정 흰칠·OCR crop 합치기) 변경 검토: 의존성 영향 없음 -->

<!-- 2026-10-30 review: dialogue_extractor.py 수동 분할선이 polygon 영역을 사각형이 아닌 영역 모양으로 가르도록 수정. 이 문서 내용 영향 없음 -->

<!-- 2026-10-31 review: dialogue_extractor.py LaMa 호출 뒤 torch GPU 작업 메모리를 비우는 래퍼 추가. 새 의존성 없음, 이 문서 내용 영향 없음 -->

<!-- 2026-11-02 review: 편집기 EditorCanvas 미적용 변경 표시(이전 분석 영역을 점선·옅게). 이 문서 내용 영향 없음 -->

<!-- 2026-11-01 review: 서버의 LaMa 호출을 작업 프로세스(pipeline/lama_worker.py)로 옮김. 표준 라이브러리만 쓰고 새 의존성 없음, 이 문서 내용 영향 없음 -->

<!-- 2026-11-05 review: app.py 영역 분석 적용 뒤 final이 있던 페이지는 Overlay를 새 masked로 다시 렌더. 이 문서 내용 영향 없음 -->

<!-- 2026-11-05 review: render_text_overlay.py 글자를 직접 입력한 영역은 번역 조각이 없어도 원본 복원을 건너뜀. 이 문서 내용 영향 없음 -->

<!-- 2026-11-08 review: OverlayCanvas.jsx 제자리 편집기 쓰기 방향에 자동 버튼 추가, 선택 상태 표시 수정. 이 문서 내용 영향 없음 -->

<!-- 2026-11-08 review: 쓰기 방향 자동 옵션 제거, layout writing_mode 기록과 첫 편집 때 방향 저장. 이 문서 내용 영향 없음 -->

## 린트

린트는 ruff로 하며 기준은 저장소 루트의 `ruff.toml`에 있습니다. ruff는 `requirements-dev.txt`에 넣지 않았고, CI는 0.13.0을 따로 설치해 `ruff check .`을 돌립니다. 로컬에서는 `.venv/bin/python -m pip install ruff==0.13.0` 뒤 `.venv/bin/ruff check .`으로 같은 검사를 합니다.

<!-- 변경 검토(2026-11-11): 진단 출력의 logging 전환, 복원 작업 기록 정리, 서버 폴더 열람 범위 제한으로 소스가 바뀜. 이 문서 내용 영향 없음 -->

<!-- 변경 검토(2026-11-11): 검출기 긴 함수의 단계 분리(결과 동일 확인), App.jsx 훅 분리로 소스가 바뀜. 이 문서 내용 영향 없음 -->
<!-- 2026-11-12 dialogue_extractor.py 지우기 보정 fill 보고 추가: 의존성 영향 없음 -->
<!-- 2026-11-12 render_text_overlay.py 배경 박스 제거: 의존성 영향 없음 -->
<!-- 2026-11-12 dialogue_extractor.py fill 모드 제거: 의존성 영향 없음 -->
