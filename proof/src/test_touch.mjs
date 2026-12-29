// 터치 화면 도우미(frontend/src/touch.js) 검사: 기기 판별, 캔버스 손가락 거르기, 보조 키
import test from "node:test";
import assert from "node:assert/strict";
import {
  altOn, canvasTouches, detectTouchUi, isPalmEvent, modifiersFor, pinStageToCanvasTouches, releaseHeldModifiers, setHeldModifier, shiftOn, trackPalms, watchLostTouchEnd,
} from "../../frontend/src/touch.js";

const MAC_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15";
const win = (maxTouchPoints, userAgent, coarse = false) => ({ navigator: { maxTouchPoints, userAgent }, matchMedia: () => ({ matches: coarse }) });

test("Mac이라고 알리는 아이패드는 터치 화면, 진짜 맥은 아니다", () => {
  assert.equal(detectTouchUi(win(5, MAC_UA)), true);
  assert.equal(detectTouchUi(win(0, MAC_UA)), false);
  assert.equal(detectTouchUi(win(10, "Windows NT 10.0", false)), false);
  assert.equal(detectTouchUi(win(10, "Android", true)), true);
  assert.equal(detectTouchUi(null), false);
});

const inside = { isConnected: true };
const button = { isConnected: true };
const detached = { isConnected: false };
const host = { contains: (node) => node === inside };

test("캔버스 밖 버튼을 누른 손가락은 빼고, 다시 그려져 빠진 캔버스의 손가락은 남긴다", () => {
  const touches = [{ target: button, id: 0 }, { target: inside, id: 1 }, { target: detached, id: 2 }];
  assert.deepEqual(canvasTouches(touches, host).map((t) => t.id), [1, 2]);
  assert.deepEqual(canvasTouches(undefined, host), []);
});

test("Apple Pencil이 닿아 있으면 손바닥은 뺀다", () => {
  const touches = [{ target: inside, id: 0, touchType: "direct" }, { target: inside, id: 1, touchType: "stylus" }];
  assert.deepEqual(canvasTouches(touches, host).map((t) => t.id), [1]);
});

test("Konva에는 캔버스 손가락만 넘기고 마우스 이벤트는 그대로 넘긴다", () => {
  const seen = [];
  const stage = { setPointersPositions: (event) => seen.push(event) };
  pinStageToCanvasTouches(stage, host);
  const changedTouches = [{ target: inside }];
  stage.setPointersPositions({ touches: [{ target: button }, { target: inside, id: 1 }], changedTouches });
  const mouse = { clientX: 1 };
  stage.setPointersPositions(mouse);
  assert.equal(seen[0].touches.length, 1);
  assert.equal(seen[0].touches[0].id, 1);
  assert.deepEqual(seen[0].changedTouches, changedTouches);
  assert.equal(seen[1], mouse);
});

test("펜을 떼는 순간 남은 손바닥을 끝점으로 읽지 않고, 손바닥이 떨어지면 다시 쓴다", () => {
  const pen = { target: inside, identifier: 11, touchType: "stylus" };
  const palm = { target: inside, identifier: 10, touchType: "direct" };
  trackPalms({ type: "touchstart", touches: [palm, pen], changedTouches: [pen] });
  const seen = [];
  const stage = { setPointersPositions: (event) => seen.push(event) };
  pinStageToCanvasTouches(stage, host);
  stage.setPointersPositions({ type: "touchend", touches: [palm], changedTouches: [pen] });
  assert.deepEqual(seen[0], { touches: [], changedTouches: [pen] });
  assert.equal(isPalmEvent({ type: "touchend", changedTouches: [palm] }), true);
  assert.equal(isPalmEvent({ type: "touchmove", changedTouches: [palm, pen] }), false);
  // 손바닥이 떨어진 뒤 새로 댄 손가락은 정상 손가락이다
  const finger = { target: inside, identifier: 10, touchType: "direct" };
  trackPalms({ type: "touchstart", touches: [{ target: inside, identifier: 12, touchType: "direct" }] });
  assert.deepEqual(canvasTouches([finger], host), [finger]);
});

test("화면 보조 키는 키보드 Shift·Alt와 합쳐서 읽는다", () => {
  assert.equal(shiftOn({ shiftKey: false }), false);
  assert.equal(shiftOn({ shiftKey: true }), true);
  setHeldModifier("shift", true);
  setHeldModifier("alt", true);
  assert.equal(shiftOn(undefined), true);
  assert.equal(altOn({ altKey: false }), true);
  releaseHeldModifiers();
  assert.equal(shiftOn({}) || altOn({}), false);
});

test("하는 일이 있는 도구에서만 보조 키가 나온다", () => {
  assert.deepEqual(modifiersFor("guidance", "dots").map(([name]) => name), ["shift", "alt"]);
  assert.deepEqual(modifiersFor("guidance", "wall"), []);
  assert.deepEqual(modifiersFor("overlay", "select").map(([name]) => name), ["shift"]);
  assert.deepEqual(modifiersFor("export", "select"), []);
});

test("떼는 신호가 빠진 터치 끌기는 마지막 자리에서 끝내고, 제때 끝난 끌기는 건드리지 않는다", async () => {
  const handlers = {};
  const before = globalThis.window;
  globalThis.window = {
    addEventListener: (type, handler) => { handlers[type] = handler; },
    removeEventListener: (type) => { delete handlers[type]; },
  };
  try {
    let drag = null;
    let finished = 0;
    const stop = watchLostTouchEnd(host, { active: () => drag, finish: () => { finished += 1; drag = null; } });
    const press = (target, pointerId = 1, pointerType = "pen") => handlers.pointerdown({ target, pointerId, pointerType });
    const wait = () => new Promise((resolve) => setTimeout(resolve, 120));
    // 정상: pointerup 바로 뒤에 touchend가 와서 끌기가 끝났다
    press(inside); drag = {};
    handlers.pointerup({ target: inside, pointerId: 1 }); drag = null;
    await wait();
    assert.equal(finished, 0);
    // touchend가 오지 않았다
    press(inside); drag = {};
    handlers.pointerup({ target: inside, pointerId: 9 }); // 다른 손가락
    await wait();
    assert.equal(finished, 0);
    handlers.pointerup({ target: inside, pointerId: 1 });
    await wait();
    assert.equal(finished, 1);
    // pointerup도 오지 않았으면 캔버스 밖 버튼을 누르는 순간 끝낸다
    press(inside); drag = {};
    handlers.touchstart({ target: inside });
    assert.equal(finished, 1);
    handlers.touchstart({ target: button });
    assert.equal(finished, 2);
    stop();
    assert.deepEqual(Object.keys(handlers), []);
  } finally {
    globalThis.window = before;
  }
});
