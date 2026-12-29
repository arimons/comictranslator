// 터치 화면(아이패드) 공용 도우미: 기기 판별, 손가락 거르기, Shift·Alt를 대신하는 화면 보조 키.
// 브라우저 API는 함수 안이나 존재 확인 뒤에만 써서 node 테스트에서도 불러올 수 있게 한다.

// 아이패드 Safari는 자신을 Mac으로 알리므로 손가락 지원 개수로 가른다(맥은 0, 아이패드는 5).
export function detectTouchUi(win = typeof window === "undefined" ? null : window) {
  const nav = win?.navigator;
  if (!nav || !(nav.maxTouchPoints > 1)) return false;
  return /iPad|iPhone|Macintosh/.test(nav.userAgent || "") || Boolean(win.matchMedia?.("(pointer: coarse)").matches);
}

export const TOUCH_UI = detectTouchUi();

// 펜과 함께 닿은 손바닥. 펜을 뗀 뒤에도 손바닥이 떨어질 때까지 계속 무시한다.
// 펜이 닿아 있는 동안만 빼면, 펜을 떼는 순간 남은 터치가 손바닥뿐이라 선·박스의 끝점이 손바닥 자리로 튄다.
const palmIds = new Set();

export function trackPalms(event) {
  if (event?.type !== "touchstart") return;
  const touches = Array.from(event.touches || []);
  const live = new Set(touches.map((touch) => touch.identifier));
  palmIds.forEach((id) => { if (!live.has(id)) palmIds.delete(id); });
  if (!touches.some((touch) => touch.touchType === "stylus")) return;
  touches.forEach((touch) => { if (touch.touchType !== "stylus") palmIds.add(touch.identifier); });
}

// 손바닥만 움직이거나 떨어진 이벤트인지
export function isPalmEvent(event) {
  const changed = Array.from(event?.changedTouches || []);
  return changed.length > 0 && changed.every((touch) => palmIds.has(touch.identifier));
}

// 손바닥 이벤트는 Konva와 캔버스 처리 어디에도 가지 않게 window 맨 앞에서 막는다.
function guardPalms(event) {
  trackPalms(event);
  if (!isPalmEvent(event) || !event.target?.closest?.(".konvajs-content")) return;
  if (event.cancelable) event.preventDefault();
  event.stopImmediatePropagation();
}
if (typeof window !== "undefined" && window.addEventListener) {
  ["touchstart", "touchmove", "touchend", "touchcancel"].forEach((type) => window.addEventListener(type, guardPalms, { capture: true, passive: false }));
}

// 터치로 시작한 끌기가 떼는 신호(touchend)를 못 받았을 때 끝내 준다. 그대로 두면 끌기가 계속 켜져 있다가
// 다음에 누른 버튼(적용 등)의 자리를 끝점으로 받아 선·박스가 화면 구석까지 늘어난다.
// active(): 터치로 시작해 진행 중인 끌기(없으면 null), finish(): 마지막으로 그린 자리에서 끝내기
export function watchLostTouchEnd(host, { active, finish }) {
  let pointer = null;
  const inHost = (event) => host.contains(event.target);
  const onDown = (event) => {
    if (event.pointerType === "mouse" || !inHost(event)) return;
    if (pointer?.type === "pen" && event.pointerType === "touch") return; // 손바닥
    pointer = { id: event.pointerId, type: event.pointerType };
  };
  const onUp = (event) => {
    if (!pointer || event.pointerId !== pointer.id) return;
    pointer = null;
    // touchend는 pointerup 바로 뒤에 온다. 잠시 기다려도 같은 끌기가 남아 있으면 신호가 빠진 것이다.
    const drag = active();
    if (drag) setTimeout(() => { if (active() === drag) finish(); }, 80);
  };
  const onOutside = (event) => { if (!inHost(event) && active()) finish(); };
  const listeners = [["pointerdown", onDown], ["pointerup", onUp], ["pointercancel", onUp], ["touchstart", onOutside], ["mousedown", onOutside]];
  listeners.forEach(([type, handler]) => window.addEventListener(type, handler, { capture: true, passive: true }));
  return () => listeners.forEach(([type, handler]) => window.removeEventListener(type, handler, { capture: true }));
}

// 캔버스에 쓸 손가락만 남긴다. 보조 키처럼 캔버스 밖 버튼을 누르고 있는 손가락은 빼고,
// Apple Pencil과 함께 닿은 손바닥도 뺀다.
// 캔버스를 다시 그리면 처음 닿은 요소가 DOM에서 빠지므로, 빠진 요소는 캔버스에서 시작한 손가락으로 본다.
export function canvasTouches(touches, host) {
  const list = Array.from(touches || []).filter((touch) => {
    if (palmIds.has(touch.identifier)) return false;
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
    ? { touches: canvasTouches(event.touches, host), changedTouches: canvasTouches(event.changedTouches, host) }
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
