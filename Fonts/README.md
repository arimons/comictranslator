# Fonts — 위치, 기본 매핑, 추가 후보

이 폴더는 코드 저장소의 폰트 자산 폴더다. `~/ComicTranslator`는 프로젝트·캐시·결과물 데이터 홈이며, 이 폴더와 별개다.

## 현재 기본값 (2026-12-22 개편)

현재 매핑의 정본은 `pipeline/font_sets.py`, `pipeline/pipeline_runner.py`, `pipeline/render_text_overlay.py`, `frontend/src/lib.js`다.

### 프로젝트 폰트 세트 (Font Set)

프로젝트 설정(`project.json`의 `overlay_font_set`)으로 4개 세트 중 하나를 고를 수 있다.

1. **`editorial_light` — 정발 얇은 톤 (안A)**:
   - `1 Normal`: `SCoreDreamCond-3Light.otf` (없을 때 `Freesentation-5Medium.ttf`)
   - `2 Bold` / 내부 `semibold`: `SCoreDreamCond-4Regular.otf`
   - `3 Shout` (`impact`): `SCoreDreamCond-5Medium.otf`
   - (하위 호환 `light`): `SCoreDreamCond-2ExtraLight.otf`
2. **`editorial_regular` — 진한 고딕 톤 (안B)**:
   - `1 Normal`: `SCoreDreamCond-4Regular.otf`
   - `2 Bold` / 내부 `semibold`: `SCoreDreamCond-5Medium.otf`
   - `3 Shout` (`impact`): `SCoreDreamCond-6Bold.otf`
   - (하위 호환 `light`): `SCoreDreamCond-3Light.otf`
3. **`legacy_freesentation` — 기존 Freesentation**:
   - `1 Normal`: `Freesentation-5Medium.ttf`
   - `2 Bold`: `Freesentation-7Bold.ttf` (내부 `semibold`: `Freesentation-6SemiBold.ttf`)
   - `3 Shout` (`impact`): `Pretendard-Black.otf`
   - (하위 호환 `light`): `Freesentation-3Light.ttf`
   - `6 Serif` (`serif_bold`): `SqRoundCondB.ttf`

4. **`editorial_kopub` — 정발 KoPub 톤 (기본, 2026-12-28 추가)**: 에스코어 장체는 낱글자 폭에 비해 자간이 넓어 글자가 길쭉해 보인다는 사용자 의견에 따라, 정발본 스크린샷에 폭과 자간을 맞춘 KoPub 계열 세트입니다.
   - `1 Normal`과 내부 `semibold`·`light`: `KpDotumT-Light.ttf`(B를 켜면 `KpDotumT-Medium.ttf`), `2 Bold`: `KpDotumT-Bold.ttf`(B를 켜면 `HanGothicCond-Heavy.otf`: `scripts/make_condensed_font.py Fonts/SourceHanSansKR-Heavy.otf Fonts/HanGothicCond-Heavy.otf --scale 0.92 --tracking -0.024 --thick-dash --family "HanGothic Condensed" --family-ko "한고딕 장체" --style Heavy`) (KoPub돋움 폭 95%, 자간 -4%. 원본은 `Fonts/source/KoPubDotum*.ttf`, 이전 90%본은 `Fonts/source/kopub_dotum_90/`)
   - `3 Shout`: `MobilePopCond.otf` (ONE 모바일 POP 폭 85%)
   - `5 Round`: 다른 세트와 같은 나눔스퀘어라운드 장체
   - `6 Serif`: `KpBatangT-Medium.ttf`, `B` 켬 시 `KpBatangT-Bold.ttf` (KoPub바탕 폭 92%, 자간 -6%)
   - 자동 분류된 내레이션(`memory_serif`)은 `auto_styles`에 따라 Round가 아니라 Serif로 그립니다. 사용자가 직접 고른 Round에는 영향이 없습니다.
   - 만들 때는 `scripts/make_condensed_font.py`에 `--scale`과 `--tracking`을 줍니다.
   - 위 파일과 후보용 `KORAILCondensed-Regular.ttf`는 재배포 허용 문구를 확인하지 못해 git으로 추적하지 않습니다. 파일이 없는 환경에서는 에스코어·본명조로 대체됩니다.

### 공통 9슬롯 (4~9)

- `4 궁서` (`gungseo`): `ChosunGs.ttf` (구 `light` 슬롯을 대체. 기존 저장본의 `font_style: "light"`는 백엔드에서 하위 호환 유지)
- `5 Round` (`memory_serif`): `SqRoundCondR.ttf` (`B` 켬 시 `SqRoundCondB.ttf`), 없을 때 `NanumSquareRoundR.ttf` → 본명조 Medium → RIDIBatang
- `6 Serif` (`serif_bold`): `SourceHanSerifKCond-SemiBold.otf` (본명조 SemiBold 가로 88% 장체, `B` 켬 시 `SourceHanSerifKCond-Bold.otf`; `legacy_freesentation` 세트는 `SqRoundCondB.ttf`)
- `B` (굵게) / `I` (기울임): 진짜 Bold 형제 파일이 있는 폰트(`SCoreDreamCond`, `SqRoundCond`, `SourceHanSerifKCond`, `Freesentation` 등)는 한 단계 굵은 폰트로 교체하고, 단일 웨이트 폰트(`ChosunGs`, `Cafe24Dongdong`, `a트랙터` 등)는 4배 슈퍼샘플링 소프트 볼드로 보정한다. `I`는 모든 폰트에 11° 우측 기울임(Affine Shear)을 적용한다.
- `7 Hand` (`handwritten`): `PenThin.ttf` (나눔손글씨 펜의 획을 얇게 깎은 수정본. `B`를 켜면 `Nanum-Rose.ttf` 장미체). 2027-01-01까지는 `NanumGiBbeumBarkEum.ttf`였고, 흘림이 강해 더 단정한 펜으로 바꿨습니다. 만든 방법: `scripts/make_thin_font.py Fonts/NanumPenScript-Regular.ttf Fonts/PenThin.ttf --inset 6 --family "Pen Thin" --family-ko "얇은 펜"`
- `8 EFX` (`serif_emphasis`, 호환 `sfx`/`efx`): 기본 세트(`editorial_kopub`)는 `YEONGJUSeonbi.ttf`(영주선비체, 끝이 둥근 굵은 붓펜 글씨. 2026-12-30 사용자 선택), 없으면 `EastSeaDokdo-Regular.ttf`(동해독도), 다른 세트는 `a트랙터.ttf`, 없을 때 해당 세트의 `impact`
- `9 Etc` (`etc`): 수동 지정 경로. UI의 최초 후보는 `Cafe24Dongdong` (`Fonts/Cafe24Dongdong.ttf`)

### 폰트별 시각 크기 자동 정규화 (`pipeline/font_sets.py`)

- `visual_scale_for_font(font_path)`가 48px 기준 한글 글리프 실제 높이를 `Freesentation-5Medium`(40px) 기준으로 정규화(`clamp [0.75, 1.55]`)한다.
- 논리 `font_size`는 원문 글자 크기 기준으로 유지하고, 폰트 변경 시 시각적 한글 크기가 튀지 않게 `load_font`와 편집기 인플레이스 입력창이 같은 배율을 적용한다.

- 2026-12-21 변경: 기본 고딕 세트를 에스코어 드림(S-Core Dream 2 ExtraLight / 3 Light / 4 Regular / 5 Medium / 6 Bold) 가로 90% 장체(`scripts/make_condensed_font.py`)로 추가·적용했습니다. 기존 `Freesentation-*.ttf`는 `legacy_freesentation` 세트 및 호환용으로 유지합니다.
- 2026-12-06 변경: 나눔스퀘어라운드가 대사에 쓰기에 글자가 넓어 보인다는 사용자 의견에 따라, 글자 모양을 가로 90%로 줄인 장체를 Serif 계열 기본으로 바꿨습니다. 자간이 아니라 글자 윤곽·글자 폭을 줄인 것이고, `scripts/make_condensed_font.py`로 원본 R·B에서 만들었습니다(힌팅은 지움). 나눔글꼴은 OFL 1.1이고 "NanumSquareRound"가 예약 글꼴 이름이라 수정본의 글꼴 이름은 "SqRound Condensed"(한글 "스퀘어라운드 장체")로 바꿨으며 저작권 표기는 그대로 두었습니다.
- 2026-12-04 변경: 일본 만화의 명조 서술체를 한글 명조(본명조)로 옮기면 획 대비가 강해 그림체와 어긋났습니다. 사용자 확인을 거쳐 Serif 계열 기본을 나눔스퀘어라운드로 바꿨습니다. Bold는 네이버 공식 웹폰트 배포처(아래 CSS가 가리키는 `NanumSquareRoundB.ttf`, 기존 R과 같은 출처)에서 받았습니다.
- 대체 글꼴(2026-12-05): 고른 글꼴에 없는 글자는 `Pretendard-Medium.otf`, 그다음 `NotoEmoji.ttf`(흑백 이모지, Google Fonts 배포본, OFL)로 그립니다. LLM 번역문에 섞여 오는 ♪ ♡ 💢 같은 기호가 빈칸으로 찍히지 않게 하려는 것입니다. 순서는 `render_text_overlay.py`의 `GLYPH_FALLBACK_FONT_PATHS`가 정본입니다. `Fonts/*`는 gitignore 대상이므로 이 파일은 `git add -f`로 올려야 다른 환경에 따라갑니다.

## 이번에 추가한 공식 배포본

> 2026-11-10 확인: 아래 5개 파일은 현재 이 폴더에 없다. 아래는 추가 당시의 기록이며, 이 문서의 "37개"라는 수도 그때 기준이다. 현재 폴더의 폰트는 32개다.

기존 파일을 덮어쓰거나 기본 매핑을 변경하지 않고 아래 5개를 추가했다.

- `SourceHanSansKR-Regular.otf` — 본고딕 Regular
- `SourceHanSansKR-Bold.otf` — 본고딕 Bold
- `SourceHanSansKR-Heavy.otf` — 본고딕 Heavy
- `NanumSquareRoundL.ttf` — 나눔스퀘어라운드 Light
- `NanumSquareRoundR.ttf` — 나눔스퀘어라운드 Regular

본명조는 기존 `SourceHanSerifK-*.otf`에 SemiBold·Bold·Heavy 등이 이미 있어 KR 서브셋 파일을 중복 추가하지 않았다. 새 파일은 `/api/fonts`의 전체 폰트 후보에 포함되지만, 기존 스타일 버튼에 자동으로 연결되는 것은 아니다.

공식 출처:
- Adobe 본고딕: https://github.com/adobe-fonts/source-han-sans/tree/release/SubsetOTF/KR
- Adobe 본명조: https://github.com/adobe-fonts/source-han-serif/tree/release
- 네이버 공식 웹폰트 목록: https://hangeul.pstatic.net/hangeul_static/css/nanum-square-round.css
- 네이버 공식 라이선스 안내: https://help.naver.com/support/contents/contents.help?serviceNo=1074&categoryNo=3497

라이선스 원문은 `licenses/`에 보관했다. 이번 확인이 기존에 모아둔 모든 폰트의 취득 경로나 사용권까지 검증했다는 의미는 아니다.

## Git으로 추적하는 폰트 (2026-11-10)

깨끗한 복제본과 CI에서도 글자 배치 테스트가 돌도록, 공개 저장소 재배포가 허용된 폰트 중 기본 매핑과 테스트가 쓰는 것만 추적한다. 저장소 용량을 고려해 본명조는 기본 매핑이 쓰는 두 굵기만 올렸다.

| 폰트 | 파일 수 | 라이선스 | 라이선스 파일 |
|---|---|---|---|
| Freesentation (3Light〜7Bold) | 5 | SIL OFL 1.1 | `licenses/Freesentation-OFL.txt` |
| Pretendard (Thin〜Black) | 9 | SIL OFL 1.1 | `licenses/Pretendard-OFL.txt` |
| SUIT-Variable | 1 | SIL OFL 1.1 | `licenses/SUIT-OFL.txt` |
| SourceHanSerifK Medium, Bold | 2 | SIL OFL 1.1 | `licenses/SourceHanSerif-OFL.txt` |
| NanumSquareRound R, B | 2 | 네이버 나눔글꼴 라이선스 | `licenses/NAVER-NanumFonts-License.txt` |
| SqRoundCond R, B (NanumSquareRound 가로 90% 수정본, 이름 변경) | 2 | 네이버 나눔글꼴 라이선스(OFL 1.1) | `licenses/NAVER-NanumFonts-License.txt` |
| EastSeaDokdo Regular (동해독도) | 1 | SIL OFL 1.1 | `licenses/EastSeaDokdo-OFL.txt` |
| PenThin (나눔손글씨 펜의 획을 얇게 깎은 수정본, 이름 변경) | 1 | SIL OFL 1.1 | `licenses/NAVER-NanumFonts-License.txt` |
| NanumGiBbeumBarkEum (클로바 나눔손글씨) | 1 | 네이버 나눔글꼴 라이선스로 판단 | `licenses/NAVER-NanumFonts-License.txt` |

- Freesentation, Pretendard, SUIT의 라이선스 파일은 각 폰트 파일에 내장된 저작권 문구와 OFL 1.1 표준 전문으로 만들었다. 공식 배포처는 각 파일 첫 줄에 적었다.
- 클로바 나눔손글씨는 공식 배포 페이지가 유상 제공·판매만 금지하고, 나눔글꼴과 같은 라이선스라는 안내는 2차 출처에서만 확인했다. 무료 공개 저장소에 두는 것은 이 조건 안이라고 판단해 포함했다. 네이버가 다른 조건을 밝히면 추적에서 뺀다.
- 영주선비체는 상업적 이용이 가능한 무료 글꼴이지만(영주시, 유료 판매와 변형 금지) 재배포 조건을 확인하지 못해 추적하지 않는다. 눈누(https://noonnu.cc/font_page/1355)의 웹 글꼴(woff2)을 모양 변경 없이 ttf로 풀어 `Fonts/YEONGJUSeonbi.ttf`에 두었다.
- 추적하지 않는 폰트와 이유: KoPub Dotum Pro, Griun_PolSensibility, a트랙터는 재배포 허용 문구가 없거나 상용이다. RIDIBatang, Nanum-Rose는 공식 문구를 확인하지 못했다. NanumBarunpen, KCC-Ahnjunggeun, 본명조의 나머지 굵기는 재배포는 가능하지만 테스트에 필요하지 않아 올리지 않았다.
- 추적하지 않는 폰트가 없으면 해당 스타일은 대체 폰트로 그려진다(기본 세트가 아닌 세트의 EFX는 Pretendard Black, Serif는 나눔스퀘어라운드가 없으면 본명조).

## 글꼴 후보용 글꼴 받기

편집기의 글꼴 후보 창은 `Fonts/`에 있는 글꼴만 보여 줍니다. 새 기기에서는 `python3 scripts/fetch_candidate_fonts.py`를 실행해 Google Fonts 저장소의 고정된 판에서 SIL OFL 글꼴 33개(약 120MB)를 받습니다. 용량이 커서 Git에는 올리지 않으며, 받지 않아도 편집기는 있는 글꼴만으로 동작합니다.

같은 스크립트가 원본 서체 판정에 쓰는 Shippori Antique(SIL OFL)도 `Fonts/reference/`에 받습니다. 이 파일이 없으면 원본 서체를 판정하지 않고 기존 자동 스타일을 씁니다.

## Git / Syncthing 주의

- 2026-11-10부터 재배포가 허용된 폰트 18개만 Git으로 추적한다(아래 "Git으로 추적하는 폰트"). 그 밖의 폰트는 여전히 `.gitignore`로 제외되며, pull만으로는 다른 기기에 설치되지 않는다.
- 현재 Developer Syncthing 공유에서는 `/NEW_COMIC_TRANSLATOR`가 폴더째 제외되어 있다. 이 문서 작업에서 Git ignore·Syncthing 규칙은 바꾸지 않았다.
- 사용자 요청으로 `sync-conflict` 폰트 사본 32개를 삭제했다. 삭제 직전 대응 원본의 존재와 SHA-256 일치를 다시 확인했으며, 남은 37개 폰트 파일의 내용·수정시각은 보존했다. `/api/fonts` 로컬 테스트에서도 충돌 사본 없이 37개가 표시되는 것을 확인했다.

## 검증 범위

- 새 5개 파일은 공식 배포본과 SHA-256 일치 및 Pillow 실제 family/style 로딩을 확인했다.
- 최초 폰트 추가 때는 기존 64개 파일의 내용과 수정시각을 보존했다. 이후 별도 승인된 충돌 사본 정리에서는 동일한 사본 32개만 삭제했고, 정상 폰트 37개와 기본 매핑은 그대로 유지했다.
- 데이터 홈을 scratch로 격리한 FastAPI TestClient에서 실제 `/api/fonts` 응답 200과 새 5개 노출, 기본값 Freesentation Medium 유지를 확인했다. 실행 중 서비스나 사용자의 프로젝트 데이터는 이 검증에 사용하지 않았다.
