// 글자 입히기에서 박스를 확대해 둔 동안, 캔버스 바깥을 누르면 확대를 닫을 자리인지 판정한다.
const OUTSIDE = ".workspace-global-topbar, .overlay-grid, .tools, .status-bar";
// 편집 툴바·도구 창·대사 목록·대화상자는 확대한 채로 쓰는 것이라 닫지 않는다.
const KEEP = "[role='dialog'], [role='alertdialog'], .inplace-toolbar-dock, .inplace-editor, .dialogue-drawer, .dialogue-dock-trigger, .dialogue-row";
const CONTROL = "button, input, select, textarea, label, a, summary, [role='button']";

// 왼쪽 도구는 눌러도 닫는다. 화면 이동만은 확대한 화면을 옮길 때 쓰므로 둔다.
export function releasesZoom(target) {
  if (!target?.closest || target.closest(KEEP)) return false;
  const tool = target.closest("[data-overlay-tool]");
  if (tool) return tool.getAttribute("data-overlay-tool") !== "hand";
  if (target.closest(".overlay-canvas-wrap") && !target.closest(".overlay-tool-column")) return false;
  if (target.closest(CONTROL)) return false;
  return Boolean(target.closest(OUTSIDE));
}
