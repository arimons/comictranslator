// Konva 캔버스 공용 보기 조작: 맞춤/확대/이동/클램프와 휠·Space·휠버튼 처리.
// 말풍선 분석(EditorCanvas)과 글자 입히기(OverlayCanvas)가 같은 규칙을 쓴다.
// - 휠·두 손가락 스크롤 = 이동, Shift+휠 = 가로 이동
// - 핀치(ctrlKey 휠)·Cmd/Ctrl+휠 = 포인터 기준 연속 확대 exp(-deltaY*k)
// - Space 누른 채 드래그, 휠 버튼 드래그, Hand 도구 = 이동
// - 터치: 두 손가락 = 핀치 확대 + 이동, Hand 도구에서 한 손가락 = 이동
//   두·세 손가락 탭과 길게 누르기는 캔버스가 준 콜백(onMultiTap, onLongPress)으로 넘긴다

import { canvasTouches, isPalmEvent } from "./touch.js";

const ZOOM_WHEEL_K = 0.01;
const ZOOM_WHEEL_DELTA_LIMIT = 25;
const MAX_ZOOM_OVER_FIT = 10;
const PAN_MARGIN = 80;
const LONG_PRESS_MS = 500;
const MULTI_TAP_MS = 350;
// 손가락이 이만큼(px) 움직이기 전까지는 탭이나 길게 누르기로 본다
const TOUCH_SLOP = 10;

// Space 누름 상태는 앱 전체에서 하나만 둔다. 붙어 있는 viewport가 있을 때만 기본 동작(스크롤·버튼 눌림)을 막는다.
const spaceState = { held: false, installed: false, viewports: new Set() };

function isTypingTarget(target) {
  const tag = target?.tagName?.toLowerCase();
  return tag === "input" || tag === "textarea" || tag === "select" || Boolean(target?.isContentEditable);
}

function setSpaceHeld(next) {
  if (spaceState.held === next) return;
  spaceState.held = next;
  spaceState.viewports.forEach((vp) => vp.refreshCursor());
}

function installSpaceTracking() {
  if (spaceState.installed || typeof window === "undefined") return;
  spaceState.installed = true;
  window.addEventListener("keydown", (event) => {
    if (event.code !== "Space" || event.isComposing || !spaceState.viewports.size) return;
    if (isTypingTarget(event.target) || event.metaKey || event.ctrlKey || event.altKey) return;
    event.preventDefault();
    setSpaceHeld(true);
  }, true);
  window.addEventListener("keyup", (event) => {
    if (event.code !== "Space") return;
    if (spaceState.held) event.preventDefault();
    setSpaceHeld(false);
  }, true);
  // 키를 뗀 순간 창이 포커스를 잃으면 keyup이 오지 않는다.
  window.addEventListener("blur", () => setSpaceHeld(false));
}

export function isSpaceHeld() {
  return spaceState.held;
}

function wheelDeltaPixels(event, host) {
  const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? (host?.clientHeight || 600) : 1;
  return { dx: event.deltaX * unit, dy: event.deltaY * unit };
}

// options
//   getHost(): stage container 요소
//   getImage(): {width, height}를 가진 이미지 (없으면 null)
//   getKey(): 페이지 key. 바뀌면 보기를 맞춤으로 되돌린다.
//   fitPadding: 맞춤 배율에 곱하는 여유 (0.98 등)
//   alignLeft: 숫자(px)면 가운데 대신 왼쪽에서 그만큼 띄워 붙인다. 오른쪽 빈 공간을 패널 자리로 쓴다.
//   rightMargin: alignLeft를 쓸 때 맞춤 배율 계산에서 오른쪽에 비울 폭(px). 없으면 alignLeft와 같다.
//   reserveRight: 맞춤 배율을 정할 때 오른쪽에 비워 둘 폭(px). 그만큼 이미지가 많이 작아지면 무시한다.
//   redraw(): 보기가 바뀌면 호출
//   onStatus(text): 상태 표시
//   isPanTool(): Hand 도구 여부
//   onGestureStart(): 두 손가락·길게 누르기가 시작돼 첫 손가락이 하던 일을 취소해야 할 때
//   onMultiTap(count, {clientX, clientY}): 두 손가락 이상으로 짧게 탭
//   canLongPress(), onLongPress({clientX, clientY}): 한 손가락 길게 누르기
//   onDetachedTouch(event): 캔버스를 다시 그려 처음 닿은 요소가 DOM에서 빠진 뒤의 한 손가락 이동·끝
export function createViewport(options) {
  const fitPadding = options.fitPadding ?? 0.98;
  // alignLeft·reserveRight·rightMargin은 숫자나 함수(화면 폭에 따라 바뀌는 값)로 받는다. 맞춤을 계산할 때마다 읽는다.
  const optionNumber = (value) => {
    const resolved = typeof value === "function" ? value() : value;
    return Number.isFinite(resolved) ? resolved : null;
  };
  let alignLeft = null;
  let reserveRight = 0;
  let rightMargin = 0;
  function readLayoutOptions() {
    alignLeft = optionNumber(options.alignLeft);
    reserveRight = optionNumber(options.reserveRight) ?? 0;
    rightMargin = optionNumber(options.rightMargin) ?? alignLeft ?? 0;
  }
  readLayoutOptions();
  let view = { key: "", mode: "fit", scale: 1, x: 0, y: 0, hostWidth: 0, hostHeight: 0 };
  let pan = null;
  let detach = null;

  function hostSize() {
    const host = options.getHost?.();
    return { width: host?.clientWidth || 800, height: host?.clientHeight || 600 };
  }

  // 화면 폭에 다 들어가는 이미지의 가로 위치. 왼쪽 정렬이어도 자리가 모자라면 가운데로 둔다.
  function restX(width, scaledW) {
    return alignLeft != null && scaledW + alignLeft <= width ? alignLeft : (width - scaledW) / 2;
  }

  function fitTransform(width, height, img) {
    readLayoutOptions();
    const scaleFor = (usableWidth) => Math.min(Math.max(1, usableWidth) / img.width, height / img.height) * fitPadding;
    let scale = scaleFor(alignLeft != null ? width - alignLeft - rightMargin : width);
    // 오른쪽 패널 자리를 비워도 이미지가 15% 넘게 작아지지 않을 때만 비운다
    if (alignLeft != null && reserveRight) {
      const reserved = scaleFor(width - alignLeft - reserveRight);
      if (reserved >= scale * 0.85) scale = reserved;
    }
    return { scale, x: restX(width, img.width * scale), y: (height - img.height * scale) / 2 };
  }

  function scaleLimits(width, height, img) {
    const fit = fitTransform(width, height, img).scale;
    return { min: fit, max: fit * MAX_ZOOM_OVER_FIT, fit };
  }

  function clamp(next, width, height, img) {
    const limits = scaleLimits(width, height, img);
    const scale = Math.min(limits.max, Math.max(limits.min, next.scale));
    const scaledW = img.width * scale;
    const scaledH = img.height * scale;
    return {
      ...next,
      scale,
      x: scaledW <= width ? restX(width, scaledW) : Math.min(PAN_MARGIN, Math.max(width - scaledW - PAN_MARGIN, next.x)),
      y: scaledH <= height ? (height - scaledH) / 2 : Math.min(PAN_MARGIN, Math.max(height - scaledH - PAN_MARGIN, next.y)),
    };
  }

  // draw 시점에 호출한다. 페이지가 바뀌면 맞춤, 크기만 바뀌면 현재 보기를 클램프한다.
  function ensure(width, height, img) {
    const key = options.getKey?.() || "";
    if (view.key !== key || !Number.isFinite(view.scale)) {
      const fit = fitTransform(width, height, img);
      view = { key, mode: "fit", ...fit, hostWidth: width, hostHeight: height };
    } else if (view.hostWidth !== width || view.hostHeight !== height) {
      view = view.mode === "fit"
        ? { ...view, ...fitTransform(width, height, img), hostWidth: width, hostHeight: height }
        : clamp({ ...view, hostWidth: width, hostHeight: height }, width, height, img);
    }
    return view;
  }

  function apply(next, statusText) {
    const img = options.getImage?.();
    if (!img) return false;
    const { width, height } = hostSize();
    view = clamp({ ...view, mode: "manual", ...next, key: options.getKey?.() || "", hostWidth: width, hostHeight: height }, width, height, img);
    if (statusText) options.onStatus?.(statusText(view));
    options.redraw?.();
    return true;
  }

  const zoomStatus = (v) => `Zoom ${Math.round(v.scale * 100)}%`;

  function zoomAt(point, factor) {
    const img = options.getImage?.();
    if (!img || !Number.isFinite(factor) || factor <= 0) return false;
    const { width, height } = hostSize();
    const limits = scaleLimits(width, height, img);
    const anchor = point || { x: width / 2, y: height / 2 };
    const nextScale = Math.min(limits.max, Math.max(limits.min, view.scale * factor));
    const imagePoint = { x: (anchor.x - view.x) / view.scale, y: (anchor.y - view.y) / view.scale };
    return apply({
      scale: nextScale,
      x: anchor.x - imagePoint.x * nextScale,
      y: anchor.y - imagePoint.y * nextScale,
    }, zoomStatus);
  }

  function fit() {
    const img = options.getImage?.();
    if (!img) return false;
    const { width, height } = hostSize();
    return apply({ ...fitTransform(width, height, img), mode: "fit" }, () => "Zoom fit");
  }

  function zoomTo(scale, point = null) {
    return zoomAt(point, scale / (view.scale || 1));
  }

  function panBy(dx, dy) {
    return apply({ x: view.x + dx, y: view.y + dy });
  }

  // rect(이미지 좌표)가 화면에 꽉 차게 확대한다. insetTop·insetRight(px)는 위쪽·오른쪽에 비워 둘 크기다(편집 툴바 자리).
  function zoomToRect(rect, padding = 0.7, insetTop = 0, insetRight = 0) {
    const img = options.getImage?.();
    if (!img || !Array.isArray(rect) || rect.length < 4) return false;
    const { width, height } = hostSize();
    const top = Math.max(0, Math.min(height * 0.6, Number(insetTop) || 0));
    const usableHeight = height - top;
    const usableWidth = width - Math.max(0, Math.min(width * 0.6, Number(insetRight) || 0));
    const [rx, ry, rw, rh] = rect.map(Number);
    const scale = Math.min(usableWidth / Math.max(1, rw), usableHeight / Math.max(1, rh)) * padding;
    const limits = scaleLimits(width, height, img);
    const nextScale = Math.min(limits.max, Math.max(limits.min, scale));
    return apply({
      scale: nextScale,
      x: usableWidth / 2 - (rx + rw / 2) * nextScale,
      y: top + usableHeight / 2 - (ry + rh / 2) * nextScale,
    }, zoomStatus);
  }

  // rect가 화면 밖에 있으면 배율은 그대로 두고 가운데로 옮긴다.
  function ensureVisible(rect, margin = 24) {
    const img = options.getImage?.();
    if (!img || !Array.isArray(rect) || rect.length < 4) return false;
    const { width, height } = hostSize();
    const [rx, ry, rw, rh] = rect.map(Number);
    const left = view.x + rx * view.scale;
    const top = view.y + ry * view.scale;
    const right = left + rw * view.scale;
    const bottom = top + rh * view.scale;
    if (left >= margin && top >= margin && right <= width - margin && bottom <= height - margin) return false;
    return apply({
      x: width / 2 - (rx + rw / 2) * view.scale,
      y: height / 2 - (ry + rh / 2) * view.scale,
    });
  }

  function refreshCursor() {
    const host = options.getHost?.();
    if (!host) return;
    const wantsGrab = spaceState.held || Boolean(options.isPanTool?.());
    host.classList.toggle("vp-grab", wantsGrab && !pan);
    host.classList.toggle("vp-grabbing", Boolean(pan));
  }

  function localPoint(event, host) {
    const bounds = host.getBoundingClientRect();
    return { x: event.clientX - bounds.left, y: event.clientY - bounds.top };
  }

  function attach() {
    const host = options.getHost?.();
    if (!host || detach) return;
    installSpaceTracking();
    spaceState.viewports.add(api);

    const onWheel = (event) => {
      event.preventDefault();
      const { dx, dy } = wheelDeltaPixels(event, host);
      if (event.ctrlKey || event.metaKey) {
        const limited = Math.max(-ZOOM_WHEEL_DELTA_LIMIT, Math.min(ZOOM_WHEEL_DELTA_LIMIT, dy));
        zoomAt(localPoint(event, host), Math.exp(-limited * ZOOM_WHEEL_K));
        return;
      }
      if (event.shiftKey && !dx) panBy(-dy, 0);
      else panBy(-dx, -dy);
    };

    const onWindowMove = (event) => {
      if (!pan) return;
      event.preventDefault();
      const dx = event.clientX - pan.lastX;
      const dy = event.clientY - pan.lastY;
      pan.lastX = event.clientX;
      pan.lastY = event.clientY;
      if (dx || dy) panBy(dx, dy);
    };
    const endPan = () => {
      if (!pan) return;
      pan = null;
      window.removeEventListener("mousemove", onWindowMove, true);
      window.removeEventListener("mouseup", endPan, true);
      window.removeEventListener("blur", endPan);
      refreshCursor();
    };
    // capture 단계에서 가로채 Konva 쪽 선택·그리기 핸들러가 같은 드래그를 받지 않게 한다.
    const onDown = (event) => {
      const isMiddle = event.button === 1;
      const isPanLeft = event.button === 0 && (spaceState.held || options.isPanTool?.());
      if (!isMiddle && !isPanLeft) return;
      event.stopPropagation();
      // pointerdown의 기본 동작을 막으면 뒤따르는 mousedown이 오지 않아 이동이 시작되지 않는다. mousedown에서만 막는다.
      if (event.type !== "mousedown") return;
      event.preventDefault();
      if (pan) return;
      pan = { lastX: event.clientX, lastY: event.clientY };
      window.addEventListener("mousemove", onWindowMove, true);
      window.addEventListener("mouseup", endPan, true);
      window.addEventListener("blur", endPan);
      refreshCursor();
    };
    const blockAux = (event) => {
      if (event.button === 1) event.preventDefault();
    };

    // 터치 제스처. 시작은 host capture에서, 진행·끝은 window capture에서 받아 Konva(stage와 드래그용 window 리스너)에 가지 않게 한다.
    // 두 손가락이 한 번 닿으면 손가락이 모두 떨어질 때까지 남은 한 손가락의 움직임도 삼킨다(영역이 끌려가는 일 방지).
    let touch = null;
    let multi = null; // 두 손가락 이상 탭 판정: { at, max, moved, center, starts }
    let longPress = null; // { timer, x, y }
    const touchesOf = (event) => canvasTouches(event.touches, host);
    const touchCenter = (touches) => {
      const [a, b] = [touches[0], touches[1]];
      const bounds = host.getBoundingClientRect();
      return {
        x: (a.clientX + b.clientX) / 2 - bounds.left,
        y: (a.clientY + b.clientY) / 2 - bounds.top,
        dist: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY),
      };
    };
    const swallow = (event) => {
      if (event.cancelable) event.preventDefault();
      event.stopPropagation();
    };
    const startTouch = (next) => {
      if (!touch) {
        window.addEventListener("touchmove", onTouchMove, { capture: true, passive: false });
        window.addEventListener("touchend", onTouchEnd, { capture: true, passive: false });
        window.addEventListener("touchcancel", onTouchEnd, { capture: true, passive: false });
        window.addEventListener("pointermove", swallowTouchPointer, true);
      }
      touch = next;
    };
    const clearLongPress = () => {
      clearTimeout(longPress?.timer);
      longPress = null;
    };
    const watchLongPress = (event) => {
      if (!longPress) return;
      const t = touchesOf(event)[0];
      if (event.type !== "touchmove" || !t || Math.hypot(t.clientX - longPress.x, t.clientY - longPress.y) > TOUCH_SLOP) clearLongPress();
    };
    const onTouchMove = (event) => {
      if (!touch) return;
      swallow(event);
      const touches = touchesOf(event);
      if (touches.length >= 2) {
        const next = touchCenter(touches);
        if (multi && !multi.moved) {
          multi.moved = touches.some((t) => {
            const start = multi.starts.get(t.identifier);
            return start && Math.hypot(t.clientX - start.x, t.clientY - start.y) > TOUCH_SLOP;
          });
          // 탭하다 조금 흔들린 것으로 화면이 움직이지 않게, 벗어난 자리부터 확대·이동을 시작한다
          touch = { mode: "pinch", ...next };
          return;
        }
        if (touch.mode !== "pinch") {
          touch = { mode: "pinch", ...next };
          return;
        }
        if (touch.dist > 0 && next.dist > 0) zoomAt({ x: next.x, y: next.y }, next.dist / touch.dist);
        panBy(next.x - touch.x, next.y - touch.y);
        touch = { mode: "pinch", ...next };
      } else if (touch.mode === "pan" && touches.length === 1) {
        const t = touches[0];
        panBy(t.clientX - touch.x, t.clientY - touch.y);
        touch = { mode: "pan", x: t.clientX, y: t.clientY };
      }
    };
    const releaseTouch = () => {
      touch = null;
      multi = null;
      window.removeEventListener("touchmove", onTouchMove, true);
      window.removeEventListener("touchend", onTouchEnd, true);
      window.removeEventListener("touchcancel", onTouchEnd, true);
      window.removeEventListener("pointermove", swallowTouchPointer, true);
    };
    const onTouchEnd = (event) => {
      if (!touch) return;
      swallow(event);
      if (event.type === "touchcancel" && multi) multi.moved = true;
      if (touchesOf(event).length === 0) {
        const done = multi;
        releaseTouch();
        if (done && !done.moved && event.type === "touchend" && Date.now() - done.at < MULTI_TAP_MS) options.onMultiTap?.(done.max, done.center);
      } else if (touch.mode === "pinch") {
        touch = { mode: "hold" };
      }
    };
    const swallowTouchPointer = (event) => {
      if (touch && event.pointerType === "touch") event.stopPropagation();
    };
    // 터치 이벤트는 처음 닿은 요소로만 간다. 그 캔버스가 다시 그려지며 DOM에서 빠지면 window까지 올라오지 않으므로 요소에서 직접 받아 넘긴다.
    const relayDetached = (event) => {
      if (event.currentTarget.isConnected || isPalmEvent(event)) return;
      watchLongPress(event);
      if (touch) {
        if (event.type === "touchmove") onTouchMove(event);
        else onTouchEnd(event);
      } else options.onDetachedTouch?.(event);
    };
    const watchTarget = (target) => {
      if (!target?.addEventListener || target === host) return;
      const finish = (event) => {
        relayDetached(event);
        if (Array.from(event.targetTouches || []).length) return;
        target.removeEventListener("touchmove", relayDetached);
        target.removeEventListener("touchend", finish);
        target.removeEventListener("touchcancel", finish);
      };
      target.addEventListener("touchmove", relayDetached, { passive: false });
      target.addEventListener("touchend", finish);
      target.addEventListener("touchcancel", finish);
    };
    const onTouchStart = (event) => {
      watchTarget(event.target);
      clearLongPress();
      const touches = touchesOf(event);
      // 손바닥이 펜보다 먼저 닿아 시작한 확대·그리기는 버리고 펜으로 새로 시작한다
      if (touches[0]?.touchType === "stylus" && event.touches.length > touches.length) {
        if (touch) releaseTouch();
        options.onGestureStart?.();
      }
      const pinch = touches.length >= 2;
      const handPan = touches.length === 1 && options.isPanTool?.();
      if (!pinch && !handPan) {
        if (touches.length === 1 && options.onLongPress && options.canLongPress?.()) {
          const { clientX, clientY } = touches[0];
          const timer = setTimeout(() => {
            longPress = null;
            options.onGestureStart?.();
            startTouch({ mode: "hold" });
            options.onLongPress({ clientX, clientY });
          }, LONG_PRESS_MS);
          longPress = { timer, x: clientX, y: clientY };
        }
        return;
      }
      swallow(event);
      if (pinch) {
        if (!touch) options.onGestureStart?.();
        if (!multi) {
          multi = {
            at: Date.now(), max: 0, moved: touch?.mode === "hold", starts: new Map(),
            center: { clientX: (touches[0].clientX + touches[1].clientX) / 2, clientY: (touches[0].clientY + touches[1].clientY) / 2 },
          };
        }
        multi.max = Math.max(multi.max, touches.length);
        touches.forEach((t) => { if (!multi.starts.has(t.identifier)) multi.starts.set(t.identifier, { x: t.clientX, y: t.clientY }); });
      }
      startTouch(pinch
        ? { mode: "pinch", ...touchCenter(touches) }
        : { mode: "pan", x: touches[0].clientX, y: touches[0].clientY });
    };
    const onTouchPointerDown = (event) => {
      // 두 번째 손가락의 pointerdown이 Konva에 새 누름으로 가지 않게 한다
      if (event.pointerType === "touch" && (touch || options.isPanTool?.())) event.stopPropagation();
    };

    host.addEventListener("wheel", onWheel, { passive: false });
    host.addEventListener("pointerdown", onDown, true);
    host.addEventListener("mousedown", onDown, true);
    host.addEventListener("auxclick", blockAux, true);
    host.addEventListener("touchstart", onTouchStart, { capture: true, passive: false });
    host.addEventListener("pointerdown", onTouchPointerDown, true);
    host.addEventListener("touchmove", watchLongPress, { capture: true, passive: true });
    host.addEventListener("touchend", watchLongPress, true);
    host.addEventListener("touchcancel", watchLongPress, true);
    refreshCursor();
    detach = () => {
      endPan();
      host.removeEventListener("wheel", onWheel);
      host.removeEventListener("pointerdown", onDown, true);
      host.removeEventListener("mousedown", onDown, true);
      host.removeEventListener("auxclick", blockAux, true);
      host.removeEventListener("touchstart", onTouchStart, true);
      host.removeEventListener("pointerdown", onTouchPointerDown, true);
      host.removeEventListener("touchmove", watchLongPress, true);
      host.removeEventListener("touchend", watchLongPress, true);
      host.removeEventListener("touchcancel", watchLongPress, true);
      clearLongPress();
      if (touch) onTouchEnd({ touches: [], cancelable: false, stopPropagation() {} });
      host.classList.remove("vp-grab", "vp-grabbing");
      spaceState.viewports.delete(api);
    };
  }

  const api = {
    get view() {
      return view;
    },
    ensure,
    fit,
    zoom100: (point = null) => zoomTo(1, point),
    zoomBy: (factor, point = null) => zoomAt(point, factor),
    zoomAt,
    panBy,
    zoomToRect,
    ensureVisible,
    refreshCursor,
    isPanning: () => Boolean(pan),
    attach,
    detach: () => {
      detach?.();
      detach = null;
    },
  };
  return api;
}
