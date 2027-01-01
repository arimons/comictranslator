// 글자 입히기에서 박스를 골랐거나 확대해 둔 동안, 캔버스 바깥을 누르면 선택과 확대를 풀 자리인지 판정한다.
const OUTSIDE = ".workspace-global-topbar, .overlay-grid, .tools, .status-bar";
// 칸과 칸 사이의 틈. 안쪽 요소가 아니라 그 자리를 직접 눌렀을 때만 해당한다.
const GAP = ".app, .workspace";
// 편집 툴바·도구 창·대사 목록·대화상자는 고른 박스에 쓰는 것이라 풀지 않는다.
const KEEP = "[role='dialog'], [role='alertdialog'], .inplace-toolbar-dock, .inplace-editor, .dialogue-drawer, .dialogue-dock-trigger, .dialogue-row";
const CONTROL = "button, input, select, textarea, label, a, summary, [role='button']";

// 왼쪽 도구는 눌러도 푼다. 화면 이동만은 확대한 화면을 옮길 때 쓰므로 둔다.
export function releasesZoom(target) {
  if (!target?.closest || target.closest(KEEP)) return false;
  const tool = target.closest("[data-overlay-tool]");
  if (tool) return tool.getAttribute("data-overlay-tool") !== "hand";
  if (target.closest(".overlay-canvas-wrap") && !target.closest(".overlay-tool-column")) return false;
  if (target.closest(CONTROL)) return false;
  return Boolean(target.closest(OUTSIDE)) || target.matches(GAP);
}
