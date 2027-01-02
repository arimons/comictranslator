// 터치 화면에서 편집 중인 글자를 고르고 잘라내기·복사·붙여넣기를 한다.
// 보이는 글자는 렌더러가 그린 그림이고 입력창은 그 위의 투명한 칸이라, iPad가 입력창 배치로 고르면 엉뚱한 줄이 칠해지고
// 편집 메뉴도 나오지 않는다. 그래서 누름을 여기서 받아 보이는 글자 자리로 고르고, 메뉴도 직접 띄운다.
import { useEffect, useRef, useState } from "react";
import { wordRangeAt } from "./textSpans.js";
import { insertText, pasteText, copySelection, dragAnchor, placeEditMenu, tapCount, visibleTextBounds } from "./touchText.js";

const LONG_PRESS_MS = 450;
const MOVE_PX = 6;
const MENU_HEIGHT = 46;

export default function TouchTextSelect({ textareaRef, geo, caret, text, space, guard, syncCaret, setStatus }) {
  const layerRef = useRef(null);
  const menuRef = useRef(null);
  const pressRef = useRef(null);
  const lastTapRef = useRef(null);
  const latest = useRef(null);
  latest.current = { geo, caret, text };
  const [pressing, setPressing] = useState(false);
  // 고른 글자가 없어도 붙여넣기 메뉴를 띄울 커서 자리(길게 누르거나 커서를 다시 눌렀을 때)
  const [askedAt, setAskedAt] = useState(null);
  const [menuWidth, setMenuWidth] = useState(0);
  useEffect(() => () => clearTimeout(pressRef.current?.timer), []);
  useEffect(() => { setAskedAt(null); }, [text]);
  useEffect(() => {
    const width = menuRef.current?.offsetWidth;
    if (width && width !== menuWidth) setMenuWidth(width);
  });

  const select = (anchor, focus) => {
    const el = textareaRef.current;
    if (!el) return;
    el.setSelectionRange(Math.min(anchor, focus), Math.max(anchor, focus), focus < anchor ? "backward" : "forward");
    syncCaret(el);
  };
  // 누른 화면 좌표를 회전 전 편집 상자 좌표로 바꾼다.
  const toLocal = (event) => {
    const wrap = layerRef.current.parentElement.offsetParent;
    const bounds = wrap.getBoundingClientRect();
    const x = event.clientX - bounds.left - wrap.clientLeft + wrap.scrollLeft - space.left - space.pivot[0];
    const y = event.clientY - bounds.top - wrap.clientTop + wrap.scrollTop - space.top - space.pivot[1];
    const angle = -space.rotation * Math.PI / 180;
    return { x: space.pivot[0] + x * Math.cos(angle) - y * Math.sin(angle), y: space.pivot[1] + x * Math.sin(angle) + y * Math.cos(angle) };
  };

  const onDown = (event) => {
    guard.onPointerDownCapture(event);
    const active = pressRef.current;
    // 펜을 쓰는 중에 닿은 손바닥과 두 번째 손가락은 무시한다. 손바닥이 먼저 닿았으면 펜이 이어받는다.
    if (active && !active.done && event.pointerId !== active.id && !(event.pointerType === "pen" && active.type !== "pen")) return;
    clearTimeout(active?.timer);
    event.currentTarget.setPointerCapture?.(event.pointerId);
    const at = toLocal(event);
    const { caret: now, text: value } = latest.current;
    const grip = dragAnchor(now, latest.current.geo, at);
    const press = { id: event.pointerId, type: event.pointerType, x: event.clientX, y: event.clientY, offset: latest.current.geo.offsetAt(at.x, at.y), grip, moved: false, caretAt: now.focused && now.start === now.end ? now.start : null };
    press.timer = setTimeout(() => {
      if (pressRef.current !== press || press.moved) return;
      const [start, end] = wordRangeAt(value, press.offset);
      press.held = [start, end];
      select(start, end);
      if (start === end) setAskedAt(start);
    }, LONG_PRESS_MS);
    pressRef.current = press;
    setPressing(true);
  };
  const onMove = (event) => {
    const press = pressRef.current;
    if (!press || press.done || event.pointerId !== press.id) return;
    // 떼는 신호가 빠진 뒤 띄운 펜이 들어오면 마지막 자리에서 끝낸다.
    if (event.buttons === 0) { finish(press); return; }
    if (!press.moved) {
      if (Math.hypot(event.clientX - press.x, event.clientY - press.y) < MOVE_PX) return;
      press.moved = true;
      clearTimeout(press.timer);
    }
    const at = toLocal(event);
    if (press.grip && !press.held) {
      select(press.grip.anchor, latest.current.geo.offsetAt(at.x + press.grip.dx, at.y + press.grip.dy));
      return;
    }
    const offset = latest.current.geo.offsetAt(at.x, at.y);
    // 길게 눌러 낱말을 고른 뒤 끌면 그 낱말은 남기고 넓힌다.
    if (press.held) select(offset < press.held[0] ? press.held[1] : press.held[0], offset < press.held[0] ? offset : Math.max(offset, press.held[1]));
    else select(press.offset, offset);
  };
  const finish = (press) => {
    press.done = true;
    clearTimeout(press.timer);
    setPressing(false);
    if (press.moved || press.held) { lastTapRef.current = null; return; }
    const tap = { at: Date.now(), x: press.x, y: press.y };
    tap.count = tapCount(lastTapRef.current, tap);
    lastTapRef.current = tap;
    const value = latest.current.text;
    if (tap.count === 2) select(...wordRangeAt(value, press.offset));
    else if (tap.count >= 3) {
      const end = value.indexOf("\n", press.offset);
      select(press.offset ? value.lastIndexOf("\n", press.offset - 1) + 1 : 0, end < 0 ? value.length : end);
    } else {
      // 빈 줄의 커서는 다음 글자 앞에 보인다. 보이는 자리가 같으면 지금 커서를 다시 누른 것으로 본다.
      const now = press.caretAt == null ? null : latest.current.geo.caretAt(press.caretAt);
      const next = latest.current.geo.caretAt(press.offset);
      const same = Boolean(now && next && now.left === next.left && now.top === next.top);
      const at = same ? press.caretAt : press.offset;
      select(at, at);
      setAskedAt(same ? at : null);
    }
  };
  const onUp = (event) => {
    event.stopPropagation();
    const press = pressRef.current;
    if (!press || press.done || event.pointerId !== press.id) return;
    finish(press);
    focusInput();
  };
  // 화면 키보드는 손을 떼는 순간에 초점을 줘야 열린다. 첫 초점 처리가 커서를 글 끝으로 옮기므로 고른 자리를 되돌린다.
  const focusInput = () => {
    const el = textareaRef.current;
    if (!el || document.activeElement === el) return;
    const range = [el.selectionStart, el.selectionEnd, el.selectionDirection];
    el.focus({ preventScroll: true });
    el.setSelectionRange(...range);
    syncCaret(el, true);
  };
  // 뒤따르는 마우스 이벤트가 입력창의 초점을 빼앗지 않게 한다.
  const onTouchEnd = (event) => {
    event.stopPropagation();
    if (event.cancelable) event.preventDefault();
    if (pressRef.current?.done) focusInput();
  };

  const run = (action) => {
    const el = textareaRef.current;
    if (!el) return;
    focusInput();
    setAskedAt(null);
    if (action === "all") select(0, el.value.length);
    else if (action === "paste") pasteText(el).then((result) => { if (result) setStatus(result); });
    else {
      copySelection(el);
      if (action === "cut") insertText(el, "");
      setStatus(action === "cut" ? "고른 글자를 잘라냈습니다" : "고른 글자를 복사했습니다");
    }
    syncCaret(el);
  };

  const end = Math.min(caret.end, text.length);
  const picked = caret.start < end;
  const bounds = visibleTextBounds(geo, text.length, 14);
  const box = space.textRect;
  const left = Math.min(bounds.left, box.left);
  const top = Math.min(bounds.top, box.top);
  const layer = { left, top, width: Math.max(bounds.right, box.left + box.width) - left, height: Math.max(bounds.bottom, box.top + box.height) - top };
  const rects = picked ? geo.selectionRects(caret.start, end) : [];
  const first = rects[0];
  const last = rects[rects.length - 1];
  const showMenu = !pressing && caret.focused && (picked || askedAt === caret.start);
  let menu = null;
  if (showMenu) {
    // 고른 글자와 박스를 화면 방향의 네모로 바꿔 메뉴 자리를 정한다.
    const point = geo.caretAt(caret.start);
    const around = rects.length ? rects : point ? [{ left: point.left, top: point.top, width: point.width || 2, height: point.height || 4 }] : [{ left: box.left, top: box.top, width: box.width, height: box.height }];
    const toWrap = (rect) => {
      const angle = space.rotation * Math.PI / 180;
      const points = [[rect.left, rect.top], [rect.left + rect.width, rect.top], [rect.left, rect.top + rect.height], [rect.left + rect.width, rect.top + rect.height]]
        .map(([x, y]) => [x - space.pivot[0], y - space.pivot[1]])
        .map(([x, y]) => [space.left + space.pivot[0] + x * Math.cos(angle) - y * Math.sin(angle), space.top + space.pivot[1] + x * Math.sin(angle) + y * Math.cos(angle)]);
      const xs = points.map(([x]) => x);
      const ys = points.map(([, y]) => y);
      return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
    };
    const picks = around.map(toWrap);
    const spot = placeEditMenu({
      pick: [Math.min(...picks.map((p) => p[0])), Math.min(...picks.map((p) => p[1])), Math.max(...picks.map((p) => p[2])), Math.max(...picks.map((p) => p[3]))],
      box: toWrap(layer),
      size: [menuWidth, MENU_HEIGHT],
      area: space.area,
      blocks: space.blocks,
    });
    menu = { ...spot, visibility: menuWidth ? undefined : "hidden" };
  }
  return (
    <>
      <div className="inplace-touch" style={{ left: space.left, top: space.top, ...(space.rotation ? { transform: `rotate(${space.rotation}deg)`, transformOrigin: `${space.pivot[0]}px ${space.pivot[1]}px` } : {}) }}>
        <div
          ref={layerRef}
          className="inplace-touch-layer"
          style={layer}
          onPointerDownCapture={onDown}
          onPointerMove={onMove}
          onPointerUp={onUp}
          onPointerCancel={onUp}
          onTouchEnd={onTouchEnd}
          onMouseDownCapture={(event) => { guard.onMouseDownCapture(event); event.preventDefault(); }}
          onMouseUpCapture={guard.onMouseUpCapture}
          onClick={guard.onClick}
          onDoubleClick={guard.onDoubleClick}
          onContextMenu={(event) => { event.preventDefault(); event.stopPropagation(); }}
        />
        {first ? <span className="inplace-grip" style={{ left: first.left, top: first.top }} /> : null}
        {last ? <span className="inplace-grip" style={{ left: last.left + last.width, top: last.top + last.height }} /> : null}
      </div>
      {menu ? (
        <div ref={menuRef} className="inplace-edit-menu" role="group" aria-label="글자 편집" style={menu} {...guard} onMouseDownCapture={(event) => { guard.onMouseDownCapture(event); event.preventDefault(); }}>
          {picked ? <button type="button" onClick={() => run("cut")}>잘라내기</button> : null}
          {picked ? <button type="button" onClick={() => run("copy")}>복사</button> : null}
          <button type="button" onClick={() => run("paste")}>붙여넣기</button>
          {text && !(caret.start === 0 && end === text.length) ? <button type="button" onClick={() => run("all")}>전체 선택</button> : null}
        </div>
      ) : null}
    </>
  );
}
