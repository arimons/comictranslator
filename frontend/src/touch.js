// 터치 화면(아이패드) 공용 도우미: 기기 판별, 손가락 거르기, Shift·Alt를 대신하는 화면 보조 키.
// 브라우저 API는 함수 안이나 존재 확인 뒤에만 써서 node 테스트에서도 불러올 수 있게 한다.

// 아이패드 Safari는 자신을 Mac으로 알리므로 손가락 지원 개수로 가른다(맥은 0, 아이패드는 5).
export function detectTouchUi(win = typeof window === "undefined" ? null : window) {
  const nav = win?.navigator;
  if (!nav || !(nav.maxTouchPoints > 1)) return false;
  return /iPad|iPhone|Macintosh/.test(nav.userAgent || "") || Boolean(win.matchMedia?.("(pointer: coarse)").matches);
}

export const TOUCH_UI = detectTouchUi();

// 캔버스에 쓸 손가락만 남긴다. 보조 키처럼 캔버스 밖 버튼을 누르고 있는 손가락은 빼고,
// Apple Pencil이 닿아 있으면 함께 닿은 손바닥도 뺀다.
// 캔버스를 다시 그리면 처음 닿은 요소가 DOM에서 빠지므로, 빠진 요소는 캔버스에서 시작한 손가락으로 본다.
export function canvasTouches(touches, host) {
  const list = Array.from(touches || []).filter((touch) => {
    const target = touch.target;
    return !target || !host || target.isConnected === false || host.contains(target);
  });
  const pen = list.filter((touch) => touch.touchType === "stylus");
  return pen.length ? pen : list;
}

// Konva는 화면 전체의 첫 손가락을 포인터로 본다. 보조 키를 누른 손가락이 포인터가 되지 않게 캔버스 손가락만 넘긴다.
export function pinStageToCanvasTouches(stage, host) {
  const original = stage.setPointersPositions.bind(stage);
  stage.setPointersPositions = (event) => original(event?.touches
    ? { touches: canvasTouches(event.touches, host), changedTouches: event.changedTouches }
    : event);
}

// 화면 보조 키 상태. 키보드의 Shift·Alt와 합쳐서 읽는다.
const held = { shift: false, alt: false };
const listeners = new Set();

export function setHeldModifier(name, on) {
  if (!(name in held) || held[name] === Boolean(on)) return;
  held[name] = Boolean(on);
  listeners.forEach((listener) => listener());
}

export function releaseHeldModifiers() {
  setHeldModifier("shift", false);
  setHeldModifier("alt", false);
}

export function subscribeModifiers(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const heldModifier = (name) => held[name];
export const shiftOn = (event) => Boolean(event?.shiftKey) || held.shift;
export const altOn = (event) => Boolean(event?.altKey) || held.alt;

// 탭·도구마다 보조 키가 하는 일. 하는 일이 없는 도구에서는 버튼을 만들지 않는다.
export function modifiersFor(activeTab, tool) {
  if (activeTab === "overlay") return tool === "select" ? [["shift", "여러 개"]] : [];
  if (activeTab !== "guidance") return [];
  if (tool === "mask") return [["shift", "사각·다각"]];
  if (tool === "dots") return [["shift", "사각형"], ["alt", "도장 원본"]];
  if (tool === "select") return [["alt", "영역 우선"]];
  return [];
}
