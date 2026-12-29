import { useEffect, useRef, useState } from "react";
import useDialogFocus from "./hooks/useDialogFocus.js";

const PICK_COUNTS_KEY = "overlay-font-pick-counts";

function readPickCounts() {
  try {
    const value = JSON.parse(window.localStorage.getItem(PICK_COUNTS_KEY) || "{}");
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

function favoriteFonts() {
  return Object.entries(readPickCounts()).sort((a, b) => b[1] - a[1]).map(([name]) => name);
}

function countPick(name) {
  const counts = readPickCounts();
  counts[name] = (Number(counts[name]) || 0) + 1;
  try { window.localStorage.setItem(PICK_COUNTS_KEY, JSON.stringify(counts)); } catch { /* 저장소를 못 쓰면 순서만 기억하지 않는다 */ }
}

// 고른 박스의 대사를 기본 세트에 없는 글꼴로 그려 비교하고, 누른 글꼴을 박스에 적용한다.
export default function FontCandidateDialog({ title, currentPath, load, onPick, onClose }) {
  const dialogRef = useDialogFocus(true);
  const [items, setItems] = useState([]);
  const [remaining, setRemaining] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const aliveRef = useRef(true);

  async function more(shown) {
    setBusy(true);
    setError("");
    try {
      const result = await load({ exclude: shown.map((item) => item.name), favorites: favoriteFonts(), shuffle: shown.length > 0 });
      if (!aliveRef.current) return;
      setItems([...shown, ...result.candidates]);
      setRemaining(result.remaining);
    } catch (reason) {
      if (aliveRef.current) setError(reason?.message || String(reason));
    } finally {
      if (aliveRef.current) setBusy(false);
    }
  }

  useEffect(() => {
    aliveRef.current = true;
    more([]);
    return () => { aliveRef.current = false; };
  }, []);

  return (
    <div className="ai-erase-backdrop font-candidates-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div ref={dialogRef} className="ai-erase-dialog wide font-candidates" role="dialog" aria-modal="true" aria-labelledby="font-candidates-title"
        onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
        <h2 id="font-candidates-title">글꼴 후보 · {title}</h2>
        <p>이 박스의 대사를 다른 글꼴로 그린 모습입니다. 누르면 박스 전체에 적용되고, 실행 취소로 되돌릴 수 있습니다.</p>
        <div className="font-candidate-grid">
          {items.map((item) => (
            <button key={item.name} type="button" className={`font-candidate${item.path === currentPath ? " active" : ""}`}
              aria-label={`${item.label} 적용`} onClick={() => { countPick(item.name); onPick(item); }}>
              <img src={item.image} alt="" />
              <span><strong>{item.label}</strong><small>{item.path === currentPath ? "지금 글꼴" : item.family}</small></span>
            </button>
          ))}
        </div>
        <div role="status">
          {busy ? <p>{items.length ? "다른 글꼴로 그리는 중입니다…" : "후보를 그리는 중입니다…"}</p> : null}
          {error ? <p className="ai-erase-note">{error}</p> : null}
          {!busy && !error && !items.length ? <p className="ai-erase-note">이 대사를 그릴 수 있는 후보 글꼴이 없습니다.</p> : null}
        </div>
        <div className="ai-erase-actions">
          <small>{items.length ? `${items.length}개를 보여 줬고 ${remaining}개가 남았습니다.` : ""}</small>
          <button type="button" onClick={onClose}>닫기</button>
          <button type="button" className="primary" disabled={busy || (!error && !remaining)} onClick={() => more(items)}>{error ? "다시 시도" : "다른 글꼴 더 보기"}</button>
        </div>
      </div>
    </div>
  );
}
