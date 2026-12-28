import { useEffect, useRef, useSyncExternalStore } from "react";
import { heldModifier, modifiersFor, releaseHeldModifiers, setHeldModifier, subscribeModifiers } from "./touch.js";

// 이보다 짧게 누르면 고정(다시 누르면 해제), 길게 누르면 누르는 동안만 켠다.
// Safari는 Apple Pencil과 손가락을 동시에 받지 못할 수 있어, 펜으로 그릴 때는 고정해서 쓴다.
const LATCH_MS = 300;

function ModifierButton({ name, label }) {
  const on = useSyncExternalStore(subscribeModifiers, () => heldModifier(name));
  const press = useRef(null);
  const end = (event) => {
    if (!press.current) return;
    const { at, wasOn } = press.current;
    press.current = null;
    const tapped = event.type === "pointerup" && Date.now() - at < LATCH_MS;
    setHeldModifier(name, tapped && !wasOn);
  };
  return (
    <button
      type="button"
      className={`touch-modifier${on ? " on" : ""}`}
      aria-pressed={on}
      onPointerDown={(event) => {
        event.currentTarget.setPointerCapture?.(event.pointerId);
        press.current = { at: Date.now(), wasOn: heldModifier(name) };
        setHeldModifier(name, true);
      }}
      onPointerUp={end}
      onPointerCancel={end}
      onContextMenu={(event) => event.preventDefault()}
      title={`${label}: 누르고 있는 동안 켜집니다. 짧게 누르면 고정되고 다시 누르면 풀립니다 (키보드 ${name === "shift" ? "Shift" : "Alt"})`}
    >{label}</button>
  );
}

// 터치 화면의 아래 막대. 엄지가 닿는 왼쪽에 보조 키·실행 취소, 오른쪽에 쪽 이동·적용을 둔다.
export function TouchBarLeft({ activeTab, tool, onUndo, onRedo, canUndo, canRedo, onCancel, onDelete, onBrush, brushWidth }) {
  // 도구나 탭을 바꾸면 고정해 둔 보조 키가 남아 뜻밖의 동작을 하지 않게 푼다.
  useEffect(() => releaseHeldModifiers, [activeTab, tool]);
  if (activeTab === "export") return null;
  return (
    <span className="touch-bar-group">
      <button type="button" className="touch-icon" onClick={onUndo} disabled={!canUndo} aria-label="실행 취소 (터치 막대)">↶</button>
      <button type="button" className="touch-icon" onClick={onRedo} disabled={!canRedo} aria-label="다시 실행 (터치 막대)">↷</button>
      {modifiersFor(activeTab, tool).map(([name, label]) => <ModifierButton key={`${tool}:${name}`} name={name} label={label} />)}
      {onBrush ? (
        <span className="touch-brush" role="group" aria-label="붓 굵기">
          <button type="button" className="touch-icon" onClick={() => onBrush(-1)} aria-label="붓 얇게">−</button>
          <em>{brushWidth}px</em>
          <button type="button" className="touch-icon" onClick={() => onBrush(1)} aria-label="붓 굵게">+</button>
        </span>
      ) : null}
      {onDelete ? <button type="button" onClick={onDelete}>삭제</button> : null}
      {onCancel ? <button type="button" onClick={onCancel}>취소</button> : null}
    </span>
  );
}

export function TouchBarRight({ onPage, pageDisabled, apply }) {
  return (
    <span className="touch-bar-group">
      <button type="button" className="touch-icon" onClick={() => onPage(-1)} disabled={pageDisabled} aria-label="이전 페이지 (터치 막대)">‹</button>
      <button type="button" className="touch-icon" onClick={() => onPage(1)} disabled={pageDisabled} aria-label="다음 페이지 (터치 막대)">›</button>
      {apply ? <button type="button" className={`primary touch-apply${apply.dirty ? " is-dirty" : ""}`} onClick={apply.run} disabled={apply.disabled}>{apply.label}</button> : null}
    </span>
  );
}
