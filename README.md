# Comic Translator Studio

일본어 만화를 한국어로 번역하는 개인 프로젝트입니다. 말풍선과 바깥 글자를 자동으로 찾아 지우고, LLM이 문맥을 읽어 번역하며, 마지막 확인은 웹 편집기에서 사람이 합니다.

## 왜 만들었나

만화 번역은 글자를 읽는 일, 번역하는 일, 원래 글자를 지우고 새 글자를 넣는 일이 한꺼번에 얽혀 있습니다. 이 프로젝트는 그 세 가지를 따로 풀고 다시 이어 붙이는 방식으로 만들었습니다.

- **글자 위치는 자동으로 찾습니다.** 말풍선 안의 글자와 말풍선 바깥의 글자(나레이션, 효과음 주변 글자)를 각각 검출하고, 글자만 지워 빈 말풍선 마스크를 만듭니다.
- **글자 인식과 번역은 비전 LLM에 맡깁니다.** 처음에는 MangaOCR, PaddleOCR, EasyOCR 같은 OCR을 검토했지만 만화체 글자의 인식 결과가 믿을 만하지 않았습니다. 그래서 검출된 영역을 번호표와 함께 한 장의 시트로 묶어 비전 LLM에 넘기는 방식으로 바꿨고, 이 방식에서 인식률과 번역 품질이 눈에 띄게 올라갔습니다. LLM은 앞뒤 대사와 인물, 말투를 함께 보고 인식과 번역을 한 번에 합니다. 이 프로젝트의 출발점이 된 선택입니다.
- **끝까지 자동화하지 않았습니다.** 검출 파라미터를 한두 개 조정해서는 모든 페이지의 결과가 맞지 않았습니다. 그래서 파라미터를 계속 만지는 대신, 약 90%는 자동으로 판정하고 나머지 약 10%는 사람이 고치는 쪽을 택했습니다. 그 사람 몫을 빠르게 하려고 만든 것이 React + Canvas 편집기입니다.

## 처리 흐름

한 페이지는 다섯 단계를 거칩니다.

| 단계 | 하는 일 | 주요 산출물 |
|---|---|---|
| 1. 글자 위치 검출 | Google Cloud Vision으로 글자 상자의 좌표를 얻습니다. 글자 내용은 여기서 쓰지 않고, 묶기와 영역 검출의 출발점으로만 씁니다 | `json/{name}_cv.json` |
| 2. 글자 묶기 | 글자 조각을 줄과 대사 단위(TG)로 묶습니다 | `json/{name}_text_groups.json` |
| 3. 영역 검출·글자 제거 | 말풍선 경계(경계 기반)와 바깥 글자(텍스트 기반)를 찾아 R 영역으로 만들고 글자를 지웁니다 | `json/{name}_regions.json`, `masked/{name}_masked.jpg` |
| 4. 인식·번역 | 영역 시트를 LLM에 보내 인식과 번역을 받습니다 | `json/{name}_integrated.json` |
| 5. 글자 입히기 | 번역문을 영역에 맞춰 배치해 최종 이미지를 만듭니다 | `final/{name}_final.jpg` |

처리 기준은 **경계 기반**(말풍선처럼 경계가 있는 글자)과 **텍스트 기반**(경계가 없는 글자) 두 가지입니다. 단계별 상세는 [파이프라인 해설](docs/pipeline_guide.html)을 참고하세요.

## 편집기

웹 편집기(FastAPI + React + Konva)에서 아래 작업을 합니다.

- 자동 검출된 영역(R)을 선택, 제외하거나 분할선·시작점·수동 영역으로 고칩니다.
- 인식된 원문과 번역문, 화자를 고칩니다. 작품별 용어집과 인물·말투 메모가 번역에 반영됩니다.
- 글자의 위치와 스타일을 조정하고, 필요한 곳은 배경을 복원합니다. 자동 지우기(LaMa·Telea) 결과가 아쉬운 페이지는 이미지 편집 모델로 글자만 지운 배경을 받아 적용할 수 있습니다(인식·번역에서 고른 제공자의 키를 쓰며, 페이지당 비용은 수 센트 수준입니다).
- 페이지별 최종 이미지와 ZIP으로 내보냅니다.

단축키와 도구별 동작은 [편집기 매뉴얼](docs/editor_manual.html)에 정리하고 있습니다. 매뉴얼은 아직 보강 중입니다.

## 시작하기

### 준비물

이 프로젝트는 외부 서비스 두 가지를 직접 연결해야 동작합니다. 키는 각자 발급받아야 하고, 사용량에 따라 비용이 발생할 수 있습니다.

1. **Google Cloud Vision API 키**: 글자 상자의 위치를 얻는 데 씁니다. Google Cloud Platform에서 프로젝트를 만들고 Cloud Vision API를 켠 뒤 API 키를 발급받습니다.
2. **LLM API 키**: 인식과 번역에 씁니다. 기본은 OpenAI이고, Gemini 모델을 고를 수도 있습니다. 사용할 서비스의 키를 발급받아 넣습니다. 페이지를 통째로 다시 그리는 AI 통번역과 AI 지우개는 인식·번역과 별도로 경로를 고릅니다. 아래 [이미지 AI 경로 고르기](#이미지-ai-경로-고르기)를 참고하세요.

그 밖에 Python 3.11이 필요합니다. 인식 단계 외의 글자 제거(LaMa)는 로컬에서 실행되며, 모델 파일(약 196MB)은 처음 사용할 때 내려받습니다.

### 설치와 실행

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

저장소 루트에 `.env`를 만들고 발급받은 키를 넣습니다. 키는 Git에 올리지 않습니다.

```dotenv
CLOUD_VISION_API_KEY=your_cloud_vision_api_key
OPENAI_API_KEY=your_openai_api_key
# 선택: Gemini API(Google AI Studio) 경로를 쓸 때만 필요합니다
# GEMINI_API_KEY=your_gemini_api_key
# 선택: Vertex(Google Cloud 청구) 경로를 쓸 때 필요합니다. AI 통번역의 기본 경로입니다
# VERTEX_API_KEY=your_vertex_api_key
# 선택: 작업 데이터 위치. 기본값은 ~/ComicTranslator
# COMIC_TRANSLATOR_HOME=/path/to/ComicTranslator
```

```sh
.venv/bin/python app.py --no-browser --port 7873
# 브라우저에서 http://127.0.0.1:7873 접속
```

빌드된 화면(`web/`)이 저장소에 들어 있어서 편집기만 쓸 때는 Node.js가 필요 없습니다. 글자는 `Fonts/` 폴더의 글꼴로 입힙니다.

### 이미지 AI 경로 고르기

AI 통번역, AI 지우개, 효과음 다시 그리기는 프로젝트마다 경로를 따로 고를 수 있습니다. 홈 화면의 작업 옵션이나 편집기 위쪽의 **AI 설정** 버튼에서 바꾸고, **연결 확인**으로 키나 로그인이 통하는지 볼 수 있습니다.

| 경로 | 비용이 나가는 곳 | 통번역 | AI 지우개 |
|---|---|---|---|
| Nano Banana 3 · Vertex | Google Cloud (체험판 크레딧 사용 가능) | **기본값, 추천** | 선택 |
| Nano Banana 3 · Gemini API | Google AI Studio (Vertex 크레딧과 별개) | 추천 | 선택 |
| GPT Image 2.5 Sunburst | OpenAI API | 선택 (한글이 깨질 수 있음) | 선택 |
| Codex | ChatGPT 요금제 사용량 | 지원 안 함 | **기본값** |

통번역은 한글이 정확한 Nano Banana 3를 권장합니다. 같은 6쪽을 비교했을 때 Sunburst는 62문장 중 11문장 이상에서 한글이 틀렸고, Nano Banana 3는 틀린 문장이 없었습니다. 표본이 작으므로 어느 쪽을 쓰든 결과의 글자는 확인하세요.

이미 ChatGPT 요금제를 쓰고 있다면 AI 지우개를 API 비용 없이 쓸 수 있습니다. 앱 서버가 도는 컴퓨터에 [Codex CLI](https://developers.openai.com/codex/cli)를 설치하고 한 번 로그인하면 됩니다.

```sh
codex login
codex login status   # "Logged in using ChatGPT"가 나오면 준비된 상태입니다
```

기본값으로 두면 Codex가 실패했을 때 API로 다시 보내므로 비용이 생길 수 있습니다. 이를 원하지 않으면 AI 지우개 경로에서 Codex를 직접 고르세요. 직접 고른 경로는 실패해도 다른 경로로 넘어가지 않습니다.

### 명령줄로 처리하기

```sh
# 인식·번역 직전까지만 처리합니다. 캐시가 없으면 Cloud Vision이 호출됩니다.
.venv/bin/python run_pipeline.py --input /path/to/pages --output ~/ComicTranslator/cli_output \
  --work-dir ~/ComicTranslator/cli_work --pre-ocr --keep-cache

# 전체 처리입니다. Cloud Vision과 LLM 비용이 발생할 수 있습니다.
.venv/bin/python run_pipeline.py --input /path/to/pages --output ~/ComicTranslator/cli_output \
  --work-dir ~/ComicTranslator/cli_work --keep-cache
```

## 현재 상태

개발 중인 개인 프로젝트입니다. 검출 규칙과 편집기는 계속 바뀌고 있고, 위 준비물 설정은 아직 `.env` 파일을 직접 고치는 방식입니다. 화면에서 키와 모델을 설정하는 기능은 계획 중입니다.

## 더 보기

- [코드 지도](docs/CODEBASE_FILE_MAP.md): 파일별 역할과 실행 경로
- [설치 의존성](docs/DEPENDENCIES.md): 버전 제약과 모델 파일
- [작품 메모와 화자 지정](docs/WORK_GLOSSARY.md): 인물·말투·고유 용어를 번역에 반영하는 방법
- [저장 구조](docs/STORAGE_LAYOUT.md): 작업 데이터가 놓이는 위치
- [편집기 MCP](docs/editor_mcp.md): 외부 에이전트가 페이지를 관찰하고 검토 제안을 남기는 방법
- [운영 메모](docs/OPERATIONS.md): 상시 서버 운영과 개발 환경 동기화
- [후속 할 일](docs/EDITOR_TODO.md)
