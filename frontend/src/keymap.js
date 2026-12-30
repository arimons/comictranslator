// 편집기 키보드·마우스 조작의 단일 정의.
// App의 keydown 디스패처, 툴바 tooltip, 단축키 도움말(?)이 모두 이 표를 읽는다.
// docs/editor_manual.html의 단축키 표는 tests/test_docs_sync.py가 이 파일과 대조한다.
//
// 항목 형식 (테스트가 정규식으로 읽으므로 id와 keys 사이에 중괄호를 두지 않는다)
//   id       고유 id. 매뉴얼 표의 <tr data-shortcut="id">와 짝을 이룬다.
//   context  "global"(모든 탭) | "guidance" | "overlay" | "floatingEditor" 또는 그 배열
//   group    도움말 묶음 이름
//   label    도움말·매뉴얼에 보이는 설명
//   kind     "key" | "pointer" (pointer는 마우스·트랙패드 조작 설명용이라 디스패처가 무시한다)
//   keys     표시용 조합 목록. [["Ctrl", "Z"]]처럼 쓰고, Ctrl은 macOS에서 Cmd로 보여 준다.
//   when     조건 이름 목록. App 디스패처의 조건 표에서 평가한다.
//   match    실제 판정. code(event.code, 문자열 또는 배열) 또는 key(event.key),
//            mod(Ctrl/Cmd), shift(true/false/"any"), alt(true/false)
//   action   App 디스패처의 동작 id, arg는 동작 인자
//   allowInInput  입력칸에 포커스가 있어도 동작
//   passive  다른 컴포넌트가 직접 처리한다. 디스패처는 건너뛰고 도움말에만 보인다.

export const IS_MAC = typeof navigator !== "undefined"
  && /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent || "");

export const KEYMAP_GROUPS = ["보기/탐색", "탭·페이지", "도구", "편집", "화자", "스타일", "적용", "대사 편집", "도움말"];

const DIGIT_CODES = (n) => [`Digit${n}`, `Numpad${n}`];

const CANVAS = ["guidance", "overlay"];

export const KEYMAP = [
  // 보기/탐색: 두 캔버스 공통
  { id: "view.pan.wheel", context: CANVAS, group: "보기/탐색", label: "화면 이동 (두 손가락 스크롤·마우스 휠, Shift+휠은 가로)", kind: "pointer", keys: [["휠"], ["Shift", "휠"]] },
  { id: "view.zoom.wheel", context: CANVAS, group: "보기/탐색", label: "확대/축소 (포인터 기준, 트랙패드 핀치 포함)", kind: "pointer", keys: [["Ctrl", "휠"], ["핀치"]] },
  { id: "view.pan.space", context: CANVAS, group: "보기/탐색", label: "누른 채 드래그해 화면 이동", kind: "pointer", keys: [["Space", "드래그"]] },
  { id: "view.pan.middle", context: CANVAS, group: "보기/탐색", label: "휠 버튼 드래그로 화면 이동", kind: "pointer", keys: [["휠 버튼", "드래그"]] },
  { id: "touch.modifier", context: CANVAS, group: "보기/탐색", label: "터치 화면: 아래 막대의 보조 버튼이 Shift·Alt를 대신함 (누르는 동안 켜지고, 짧게 누르면 고정)", kind: "pointer", keys: [["보조 버튼"]] },
  { id: "view.fit.dblclick", context: CANVAS, group: "보기/탐색", label: "빈 곳 더블클릭: 화면 맞춤", kind: "pointer", keys: [["더블클릭"]] },
  { id: "view.fit", context: CANVAS, group: "보기/탐색", label: "화면 맞춤", kind: "key", keys: [["Shift", "1"]], match: { code: DIGIT_CODES(1), shift: true }, action: "view.fit" },
  { id: "view.zoom100", context: CANVAS, group: "보기/탐색", label: "100% (실제 픽셀)", kind: "key", keys: [["Shift", "0"]], match: { code: DIGIT_CODES(0), shift: true }, action: "view.zoom100" },
  { id: "view.zoomSelection", context: CANVAS, group: "보기/탐색", label: "선택 항목으로 확대", kind: "key", keys: [["Shift", "2"]], match: { code: DIGIT_CODES(2), shift: true }, action: "view.zoomSelection" },
  { id: "view.fit.mod", context: CANVAS, group: "보기/탐색", label: "화면 맞춤 (브라우저 확대 대신)", kind: "key", keys: [["Ctrl", "0"]], allowInInput: true, match: { code: DIGIT_CODES(0), mod: true, shift: "any" }, action: "view.fit" },
  { id: "view.zoomIn", context: CANVAS, group: "보기/탐색", label: "확대", kind: "key", keys: [["Ctrl", "="]], allowInInput: true, match: { code: ["Equal", "NumpadAdd"], mod: true, shift: "any" }, action: "view.zoomIn" },
  { id: "view.zoomOut", context: CANVAS, group: "보기/탐색", label: "축소", kind: "key", keys: [["Ctrl", "-"]], allowInInput: true, match: { code: ["Minus", "NumpadSubtract"], mod: true, shift: "any" }, action: "view.zoomOut" },
  { id: "overlay.peek.clean", context: "overlay", group: "보기/탐색", label: "누르는 동안 경계선·번호표를 숨기고 완성된 모습 보기", kind: "key", keys: [["\\"]], passive: true },
  { id: "overlay.peek.original", context: "overlay", group: "보기/탐색", label: "누르는 동안 같은 자리에 원본 보기", kind: "key", keys: [["Shift", "\\"]], passive: true },

  // 탭·페이지: 모든 탭
  { id: "tab.guidance", context: "global", group: "탭·페이지", label: "영역 분석 탭", kind: "key", keys: [["Alt", "1"]], match: { code: DIGIT_CODES(1), alt: true }, action: "tab", arg: "guidance" },
  { id: "tab.overlay", context: "global", group: "탭·페이지", label: "글자 입히기 탭", kind: "key", keys: [["Alt", "2"]], match: { code: DIGIT_CODES(2), alt: true }, action: "tab", arg: "overlay" },
  { id: "tab.export", context: "global", group: "탭·페이지", label: "내보내기 탭", kind: "key", keys: [["Alt", "3"]], match: { code: DIGIT_CODES(3), alt: true }, action: "tab", arg: "export" },
  { id: "tab.toggle", context: "global", group: "탭·페이지", label: "영역 분석 ↔ 글자 입히기 오가기 (내보내기 탭에서는 영역 분석으로)", kind: "key", keys: [["`"]], match: { code: "Backquote" }, action: "tab.toggle" },
  { id: "drawer.jobs", context: "global", group: "탭·페이지", label: "번역·작업 드로어 열기/닫기", kind: "key", keys: [["Alt", "4"]], match: { code: DIGIT_CODES(4), alt: true }, action: "drawer.jobs" },
  { id: "page.prev", context: "global", group: "탭·페이지", label: "이전 페이지", kind: "key", keys: [["PgUp"], ["Alt", "←"]], match: [{ code: "PageUp" }, { code: "ArrowLeft", alt: true }], action: "page.prev" },
  { id: "page.prev.arrow", context: "global", group: "탭·페이지", label: "이전 페이지 (선택한 영역·TG가 없을 때)", kind: "key", when: ["nothingSelected"], keys: [["←"]], match: { code: "ArrowLeft" }, action: "page.prev" },
  { id: "page.next.arrow", context: "global", group: "탭·페이지", label: "다음 페이지 (선택한 영역·TG가 없을 때)", kind: "key", when: ["nothingSelected"], keys: [["→"]], match: { code: "ArrowRight" }, action: "page.next" },
  { id: "page.next", context: "global", group: "탭·페이지", label: "다음 페이지", kind: "key", keys: [["PgDn"], ["Alt", "→"]], match: [{ code: "PageDown" }, { code: "ArrowRight", alt: true }], action: "page.next" },

  // 도구
  { id: "guidance.tool.select", context: "guidance", group: "도구", label: "선택", kind: "key", keys: [["V"]], match: { code: "KeyV" }, action: "tool", arg: "select" },
  { id: "guidance.tool.hand", context: "guidance", group: "도구", label: "화면 이동", kind: "key", keys: [["H"]], match: { code: "KeyH" }, action: "tool", arg: "hand" },
  { id: "guidance.tg.delete", context: "guidance", group: "편집", label: "선택한 TG/R 제외", kind: "key", keys: [["D"]], match: { code: "KeyD" }, action: "guidance.tg.delete" },
  { id: "guidance.tool.tg-split", context: "guidance", group: "도구", label: "TG 분할", kind: "key", keys: [["T"]], match: { code: "KeyT" }, action: "tool", arg: "tg-split" },
  { id: "guidance.tool.wall", context: "guidance", group: "도구", label: "Edge 장벽", kind: "key", keys: [["E"]], match: { code: "KeyE" }, action: "tool", arg: "wall" },
  { id: "guidance.tool.bubble", context: "guidance", group: "도구", label: "경계 기반 시작점", kind: "key", keys: [["B"]], match: { code: "KeyB" }, action: "tool", arg: "bubble" },
  { id: "guidance.tool.region-split", context: "guidance", group: "도구", label: "영역 분할", kind: "key", keys: [["S"]], match: { code: "KeyS" }, action: "tool", arg: "region-split" },
  { id: "guidance.tool.ubox", context: "guidance", group: "도구", label: "텍스트 기반 영역 (겹치거나 맞닿게 여러 번 그리면 한 영역으로 이어 붙음: T자·ㄱ자 모양)", kind: "key", keys: [["U"]], match: { code: "KeyU" }, action: "tool", arg: "ubox" },
  { id: "guidance.tool.mask", context: "guidance", group: "도구", label: "지우기 보정: 놓친 곳을 칠해 흰칠하고 영역의 OCR 마스크에 더하기 (선택한 R, 없으면 가장 많이 겹치는 영역)", kind: "key", keys: [["M"]], match: { code: "KeyM" }, action: "tool", arg: "mask" },
  { id: "guidance.tool.dots", context: "guidance", group: "도구", label: "주변 채우기: 지워진 마스크 화면에서 어색한 곳을 칠하면 주변 도트로 바로 채움 (배경 복원 패치로 저장)", kind: "key", keys: [["P"]], match: { code: "KeyP" }, action: "tool", arg: "dots" },
  { id: "guidance.mask.brushSmaller", context: "guidance", group: "도구", label: "지우기 보정 붓 굵기 줄이기", kind: "key", when: ["maskTool"], keys: [["["]], match: { code: "BracketLeft" }, action: "guidance.maskBrush", arg: -1 },
  { id: "guidance.mask.brushBigger", context: "guidance", group: "도구", label: "지우기 보정 붓 굵기 키우기", kind: "key", when: ["maskTool"], keys: [["]"]], match: { code: "BracketRight" }, action: "guidance.maskBrush", arg: 1 },
  { id: "guidance.mask.rect", context: "guidance", group: "도구", label: "지우기 보정: 사각형으로 칠하기", kind: "pointer", keys: [["Shift", "드래그"]] },
  { id: "guidance.mask.dot", context: "guidance", group: "도구", label: "지우기 보정: 누른 자리에 붓 굵기만큼 점 칠하기", kind: "pointer", keys: [["클릭"]] },
  { id: "guidance.mask.polygon", context: "guidance", group: "도구", label: "지우기 보정: 경계를 따라 찍어 다각형으로 칠하기 (찍는 중에는 클릭마다 꼭짓점, 첫 점을 다시 누르면 닫힘)", kind: "pointer", keys: [["Shift", "클릭"]] },
  { id: "guidance.mask.polygonClose", context: "guidance", group: "도구", label: "지우기 보정: 찍던 다각형 닫기 (Esc는 취소)", kind: "key", when: ["maskPolygon"], keys: [["Enter"]], match: { code: ["Enter", "NumpadEnter"] }, action: "guidance.maskPolygonClose" },
  { id: "overlay.tool.eraser", context: "overlay", group: "도구", label: "지우개 (켜기/끄기)", kind: "key", keys: [["E"]], match: { code: "KeyE" }, action: "tool", arg: "eraser" },
  { id: "overlay.tool.textbox", context: "overlay", group: "도구", label: "텍스트 박스 추가 (켜기/끄기): 번역문이 없는 자리에 드래그해 박스를 그리고 글 입력", kind: "key", keys: [["T"]], match: { code: "KeyT" }, action: "tool", arg: "textbox" },

  // 편집
  { id: "edit.escape.guidance", context: "guidance", group: "편집", label: "단계별 해제: 찍던 다각형 취소 → 선택 해제 → Select 도구", kind: "key", keys: [["Esc"]], match: { code: "Escape", shift: "any" }, action: "escape" },
  { id: "edit.escape.overlay", context: "overlay", group: "편집", label: "단계별 해제: 대사 편집 끝내기 → 박스 확대 닫기 → 선택 해제 → Select 도구", kind: "key", keys: [["Esc"]], match: { code: "Escape", shift: "any" }, action: "escape" },
  { id: "edit.undo", context: CANVAS, group: "편집", label: "실행 취소", kind: "key", keys: [["Ctrl", "Z"]], match: { code: "KeyZ", mod: true }, action: "undo" },
  { id: "edit.redo", context: CANVAS, group: "편집", label: "다시 실행", kind: "key", keys: [["Ctrl", "Shift", "Z"]], match: { code: "KeyZ", mod: true, shift: true }, action: "redo" },
  { id: "edit.redo.y", context: CANVAS, group: "편집", label: "다시 실행 (Windows·Linux)", kind: "key", platform: "nonMac", keys: [["Ctrl", "Y"]], match: { code: "KeyY", mod: true }, action: "redo" },
  { id: "guidance.delete", context: "guidance", group: "편집", label: "선택한 TG/R 제외. 선택이 없으면 포인터 아래 가이드/TG/영역 삭제", kind: "key", keys: [["Delete"], ["Backspace"]], match: { code: ["Delete", "Backspace"] }, action: "delete" },
  { id: "guidance.nextRegion", context: "guidance", group: "화자", label: "다음 영역 선택 (읽는 순서)", kind: "key", keys: [["Tab"]], match: { code: "Tab" }, action: "guidance.cycleRegion", arg: 1 },
  { id: "guidance.prevRegion", context: "guidance", group: "화자", label: "이전 영역 선택", kind: "key", keys: [["Shift", "Tab"]], match: { code: "Tab", shift: true }, action: "guidance.cycleRegion", arg: -1 },
  // 비교 미리보기 전환: 선택이 없을 때만 동작한다(선택이 있으면 같은 숫자키가 화자 지정). 화자 항목보다 앞에 둬야 먼저 판정된다.
  { id: "guidance.compare.masked", context: "guidance", group: "보기/탐색", label: "비교 미리보기: 마스크 (선택한 영역·TG가 없을 때)", kind: "key", when: ["nothingSelected"], keys: [["1"]], match: { code: DIGIT_CODES(1) }, action: "guidance.compare", arg: "masked" },
  { id: "guidance.compare.source", context: "guidance", group: "보기/탐색", label: "비교 미리보기: 원본 (선택한 영역·TG가 없을 때)", kind: "key", when: ["nothingSelected"], keys: [["2"]], match: { code: DIGIT_CODES(2) }, action: "guidance.compare", arg: "source" },
  { id: "guidance.compare.final", context: "guidance", group: "보기/탐색", label: "비교 미리보기: 최종 출력 (선택한 영역·TG가 없을 때)", kind: "key", when: ["nothingSelected"], keys: [["3"]], match: { code: DIGIT_CODES(3) }, action: "guidance.compare", arg: "final" },
  { id: "guidance.compare.sheet", context: "guidance", group: "보기/탐색", label: "비교 미리보기: OCR 시트 (선택한 영역·TG가 없을 때)", kind: "key", when: ["nothingSelected"], keys: [["4"]], match: { code: DIGIT_CODES(4) }, action: "guidance.compare", arg: "sheet" },
  { id: "guidance.speaker", context: "guidance", group: "화자", label: "선택 영역의 화자를 작품 메모 n번 인물로 지정 후 다음 R(번호순)로 이동 (주인공 1번)", kind: "key", keys: [["1-8"]], match: { code: [1, 2, 3, 4, 5, 6, 7, 8].flatMap(DIGIT_CODES) }, action: "guidance.speaker", arg: "digit" },
  { id: "guidance.speaker.other", context: "guidance", group: "화자", label: "기타: 전체 인물 목록에서 검색해 지정", kind: "key", keys: [["9"]], match: { code: DIGIT_CODES(9) }, action: "guidance.speaker", arg: 9 },
  { id: "guidance.speaker.narration", context: "guidance", group: "화자", label: "선택 영역을 내레이션으로 지정 (중립 서술체)", kind: "key", keys: [["N"]], match: { code: "KeyN" }, action: "guidance.speaker", arg: "narration" },
  { id: "guidance.speaker.clear", context: "guidance", group: "화자", label: "화자 지정 해제 (텍스트 기반 영역은 주인공 기본값으로 돌아감)", kind: "key", keys: [["0"]], match: { code: DIGIT_CODES(0) }, action: "guidance.speaker", arg: 0 },
  { id: "touch.undo", context: CANVAS, group: "편집", label: "터치 화면: 실행 취소", kind: "pointer", keys: [["세 손가락 탭"]] },
  { id: "touch.menu", context: "guidance", group: "편집", label: "터치 화면: 우클릭 메뉴 열기 (길게 누르기는 선택 도구에서만)", kind: "pointer", keys: [["두 손가락 탭"], ["길게 누르기"]] },
  { id: "guidance.rightClick", context: "guidance", group: "편집", label: "우클릭 메뉴: TG 제외·이 처리 영역 제외·가이드 삭제", kind: "pointer", keys: [["우클릭"]] },
  { id: "overlay.nudge", context: "overlay", group: "편집", label: "선택한 글자 상자 1px 이동 (선택이 없으면 ←/→는 페이지 이동)", kind: "key", when: ["regionSelected"], keys: [["←"], ["→"], ["↑"], ["↓"]], match: { code: ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"] }, action: "overlay.nudge", arg: 1 },
  { id: "overlay.nudge.big", context: "overlay", group: "편집", label: "선택한 글자 상자 10px 이동", kind: "key", when: ["regionSelected"], keys: [["Shift", "←"], ["Shift", "→"], ["Shift", "↑"], ["Shift", "↓"]], match: { code: ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"], shift: true }, action: "overlay.nudge", arg: 10 },
  { id: "overlay.nextRegion", context: "overlay", group: "편집", label: "다음 박스 선택 (읽는 순서)", kind: "key", keys: [["Tab"]], match: { code: "Tab" }, action: "overlay.cycleRegion", arg: 1 },
  { id: "overlay.prevRegion", context: "overlay", group: "편집", label: "이전 박스 선택", kind: "key", keys: [["Shift", "Tab"]], match: { code: "Tab", shift: true }, action: "overlay.cycleRegion", arg: -1 },
  { id: "overlay.dialogue.next", context: "overlay", group: "편집", label: "다음 대사 (대사 리스트 필터 적용)", kind: "key", keys: [["J"]], match: { code: "KeyJ" }, action: "overlay.dialogue", arg: 1 },
  { id: "overlay.dialogue.prev", context: "overlay", group: "편집", label: "이전 대사", kind: "key", keys: [["K"]], match: { code: "KeyK" }, action: "overlay.dialogue", arg: -1 },
  { id: "overlay.dialogue.confirm", context: "overlay", group: "편집", label: "대사를 확인으로 표시하고 다음 대사로", kind: "key", when: ["regionSelected"], keys: [["Y"]], match: { code: "KeyY" }, action: "overlay.dialogue.confirm" },
  { id: "overlay.dialogue.ask", context: "overlay", group: "편집", label: "대사를 질문으로 표시 (다시 누르면 해제)", kind: "key", when: ["regionSelected"], keys: [["Q"]], match: { code: "KeyQ" }, action: "overlay.dialogue.ask" },
  { id: "overlay.openEditor", context: "overlay", group: "편집", label: "선택한 박스의 글 편집 시작", kind: "key", when: ["regionSelected"], keys: [["Enter"]], match: { code: ["Enter", "NumpadEnter"] }, action: "overlay.openEditor" },
  { id: "overlay.delete", context: "overlay", group: "편집", label: "선택한 지우개 영역 삭제. 없으면 선택한 박스 삭제: 직접 추가한 텍스트 박스는 지우고, 번역 박스는 번역문을 빼고 원본으로 되돌림 (다시 누르면 되살림). Backspace는 지우개 영역만 지움", kind: "key", keys: [["Delete"]], match: { code: ["Delete", "Backspace"] }, action: "delete" },
  { id: "overlay.resetLayout", context: "overlay", group: "편집", label: "선택한 박스의 위치·크기·회전 수동값 초기화 (대사·스타일은 유지)", kind: "key", when: ["regionSelected"], keys: [["Shift", "Delete"], ["Shift", "Backspace"]], match: { code: ["Delete", "Backspace"], shift: true }, action: "overlay.resetLayout" },
  { id: "overlay.rotateSnap", context: "overlay", group: "편집", label: "회전 핸들 드래그 중 15° 단위로 맞춤", kind: "pointer", keys: [["Shift", "회전 드래그"]] },
  { id: "overlay.editor.dblclick", context: "overlay", group: "편집", label: "박스 더블클릭: 글 편집 시작 (한 번 클릭은 확대와 툴바만)", kind: "pointer", keys: [["박스 더블클릭"]] },

  // 스타일 (글자 입히기)
  { id: "overlay.style.normal", context: "overlay", group: "스타일", label: "Normal 스타일", kind: "key", when: ["regionSelected"], keys: [["1"]], match: { code: DIGIT_CODES(1) }, action: "overlay.style", arg: "normal" },
  { id: "overlay.style.bold", context: "overlay", group: "스타일", label: "Bold 스타일", kind: "key", when: ["regionSelected"], keys: [["2"]], match: { code: DIGIT_CODES(2) }, action: "overlay.style", arg: "bold" },
  { id: "overlay.style.impact", context: "overlay", group: "스타일", label: "Shout 스타일", kind: "key", when: ["regionSelected"], keys: [["3"]], match: { code: DIGIT_CODES(3) }, action: "overlay.style", arg: "impact" },
  { id: "overlay.style.gungseo", context: "overlay", group: "스타일", label: "궁서 스타일", kind: "key", when: ["regionSelected"], keys: [["4"]], match: { code: DIGIT_CODES(4) }, action: "overlay.style", arg: "gungseo" },
  { id: "overlay.style.memory_serif", context: "overlay", group: "스타일", label: "Round 스타일", kind: "key", when: ["regionSelected"], keys: [["5"]], match: { code: DIGIT_CODES(5) }, action: "overlay.style", arg: "memory_serif" },
  { id: "overlay.style.serif_bold", context: "overlay", group: "스타일", label: "Serif 스타일", kind: "key", when: ["regionSelected"], keys: [["6"]], match: { code: DIGIT_CODES(6) }, action: "overlay.style", arg: "serif_bold" },
  { id: "overlay.style.handwritten", context: "overlay", group: "스타일", label: "Hand 스타일", kind: "key", when: ["regionSelected"], keys: [["7"]], match: { code: DIGIT_CODES(7) }, action: "overlay.style", arg: "handwritten" },
  { id: "overlay.style.serif_emphasis", context: "overlay", group: "스타일", label: "EFX 스타일", kind: "key", when: ["regionSelected"], keys: [["8"]], match: { code: DIGIT_CODES(8) }, action: "overlay.style", arg: "serif_emphasis" },
  { id: "overlay.style.etc", context: "overlay", group: "스타일", label: "Etc 스타일", kind: "key", when: ["regionSelected"], keys: [["9"]], match: { code: DIGIT_CODES(9) }, action: "overlay.style", arg: "etc" },
  { id: "overlay.fontBigger", context: "overlay", group: "스타일", label: "글자 크기 +3 (Shift는 +1)", kind: "key", when: ["regionSelected"], keys: [["="], ["Shift", "="]], match: { code: ["Equal", "NumpadAdd"], shift: "any" }, action: "overlay.fontSize", arg: 1 },
  { id: "overlay.fontSmaller", context: "overlay", group: "스타일", label: "글자 크기 -3 (Shift는 -1)", kind: "key", when: ["regionSelected"], keys: [["-"], ["Shift", "-"]], match: { code: ["Minus", "NumpadSubtract"], shift: "any" }, action: "overlay.fontSize", arg: -1 },
  { id: "overlay.fontBase", context: "overlay", group: "스타일", label: "글자 크기를 프로젝트 기준 크기로 맞추기", kind: "key", when: ["regionSelected"], keys: [["0"]], match: { code: DIGIT_CODES(0) }, action: "overlay.fontBase" },
  { id: "overlay.align.left", context: "overlay", group: "스타일", label: "글자 왼쪽 정렬", kind: "key", when: ["regionSelected"], keys: [["L"]], match: { code: "KeyL" }, action: "overlay.align", arg: "left" },
  { id: "overlay.align.center", context: "overlay", group: "스타일", label: "글자 가운데 정렬", kind: "key", when: ["regionSelected"], keys: [["C"]], match: { code: "KeyC" }, action: "overlay.align", arg: "center" },
  { id: "overlay.align.right", context: "overlay", group: "스타일", label: "글자 오른쪽 정렬", kind: "key", when: ["regionSelected"], keys: [["R"]], match: { code: "KeyR" }, action: "overlay.align", arg: "right" },
  { id: "overlay.style.boldToggle", context: "overlay", group: "스타일", label: "굵게 (Bold) 켜기/끄기", kind: "key", when: ["regionSelected"], keys: [["B"]], match: { code: "KeyB" }, action: "overlay.boldToggle" },
  { id: "overlay.style.italicToggle", context: "overlay", group: "스타일", label: "기울임 (Italic) 켜기/끄기", kind: "key", when: ["regionSelected"], keys: [["I"]], match: { code: "KeyI" }, action: "overlay.italicToggle" },
  { id: "overlay.writing.horizontal", context: "overlay", group: "스타일", label: "가로쓰기", kind: "key", when: ["regionSelected"], keys: [["H"]], match: { code: "KeyH" }, action: "overlay.writingMode", arg: "horizontal" },
  { id: "overlay.writing.vertical", context: "overlay", group: "스타일", label: "세로쓰기", kind: "key", when: ["regionSelected"], keys: [["V"]], match: { code: "KeyV" }, action: "overlay.writingMode", arg: "vertical" },
  { id: "overlay.orientation", context: "overlay", group: "스타일", label: "쓰기 방향 전환: 가로 ↔ 세로", kind: "key", when: ["regionSelected"], keys: [["O"]], match: { code: "KeyO" }, action: "overlay.orientation" },

  // 적용
  { id: "guidance.apply", context: "guidance", group: "적용", label: "변경사항 적용 (그어 둔 가이드로 영역 다시 계산)", kind: "key", keys: [["Ctrl", "Enter"]], allowInInput: true, match: { code: ["Enter", "NumpadEnter"], mod: true }, action: "apply" },
  { id: "overlay.apply", context: "overlay", group: "적용", label: "글자 입히기 적용", kind: "key", keys: [["Ctrl", "Enter"]], allowInInput: true, when: ["notInFloatingEditor"], match: { code: ["Enter", "NumpadEnter"], mod: true }, action: "apply" },

  // 대사 편집 팝업
  { id: "editor.commit", context: "floatingEditor", group: "대사 편집", label: "대사 저장 후 다시 그리기, 확인으로 표시하고 다음 대사로", kind: "key", keys: [["Ctrl", "Enter"]], allowInInput: true, when: ["inFloatingEditor"], match: { code: ["Enter", "NumpadEnter"], mod: true }, action: "editor.commit" },
  { id: "editor.cancel", context: "floatingEditor", group: "대사 편집", label: "편집 끝내기 (입력은 이미 반영됨, 확대는 유지. 한 번 더 누르면 확대 닫기)", kind: "key", keys: [["Esc"]], allowInInput: true, match: { code: "Escape", shift: "any" }, action: "editor.cancel" },

  // 도움말
  { id: "help.toggle", context: "global", group: "도움말", label: "단축키 도움말 열기/닫기", kind: "key", keys: [["?"]], match: [{ code: "Slash", shift: true }, { key: "?", shift: "any" }], action: "help.toggle" },

];

function contextsOf(entry) {
  return Array.isArray(entry.context) ? entry.context : [entry.context];
}

export function entryInContext(entry, context) {
  return contextsOf(entry).includes(context);
}

export function entryVisibleOnPlatform(entry) {
  if (entry.platform === "nonMac") return !IS_MAC;
  if (entry.platform === "mac") return IS_MAC;
  return true;
}

function codeMatches(expected, code) {
  if (expected == null) return true;
  return Array.isArray(expected) ? expected.includes(code) : expected === code;
}

function singleMatch(match, event) {
  const mod = Boolean(event.metaKey || event.ctrlKey);
  if (Boolean(match.mod) !== mod) return false;
  if (Boolean(match.alt) !== Boolean(event.altKey)) return false;
  const shift = match.shift ?? false;
  if (shift !== "any" && Boolean(shift) !== Boolean(event.shiftKey)) return false;
  if (match.code != null && !codeMatches(match.code, event.code)) return false;
  if (match.key != null && match.key !== event.key) return false;
  return match.code != null || match.key != null;
}

export function eventMatches(entry, event) {
  if (!entry.match) return false;
  const list = Array.isArray(entry.match) ? entry.match : [entry.match];
  return list.some((match) => singleMatch(match, event));
}

// 키 토큰을 플랫폼 표기로 바꾼다. macOS는 기호, 그 밖은 영문 이름.
const MAC_TOKENS = { Ctrl: "⌘", Alt: "⌥", Shift: "⇧", Enter: "↩", Backspace: "⌫", Delete: "⌦", Esc: "esc" };

export function formatToken(token) {
  return IS_MAC ? (MAC_TOKENS[token] || token) : token;
}

export function formatCombo(combo) {
  return combo.map(formatToken).join(IS_MAC ? "" : "+");
}

export function formatKeys(entry) {
  return (entry.keys || []).map(formatCombo).join(" / ");
}

// 툴바 tooltip용: 컨텍스트와 동작/인자로 첫 키 조합을 찾는다.
export function shortcutFor(context, action, arg) {
  const entry = KEYMAP.find((item) => entryInContext(item, context) && item.action === action && (arg === undefined || item.arg === arg));
  return entry ? formatCombo(entry.keys[0]) : "";
}

export function shortcutById(id) {
  const entry = KEYMAP.find((item) => item.id === id);
  return entry ? formatKeys(entry) : "";
}

// 도움말에 보일 항목: 현재 탭 + 전역 (+ overlay 탭이면 대사 편집 팝업)
export function helpEntriesFor(activeTab) {
  const contexts = new Set(["global", activeTab]);
  if (activeTab === "overlay") contexts.add("floatingEditor");
  return KEYMAP.filter((entry) => entryVisibleOnPlatform(entry) && contextsOf(entry).some((context) => contexts.has(context)));
}
