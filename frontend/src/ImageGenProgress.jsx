import { useEffect, useRef, useState } from "react";

const STATUS_LABEL = { queued: "대기", running: "만드는 중", done: "완료", skipped: "건너뜀", failed: "실패" };

export function clock(ms) {
  const sec = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
}

// AI 통번역 대기열 카드. 화면을 가리지 않아 만드는 동안 다른 페이지를 편집하거나 더 의뢰할 수 있다.
// 접어 두어도 한 장이 끝날 때마다 다시 펼쳐지고, 모두 끝나면 결과를 확인할지 묻는다. 포커스는 빼앗지 않는다.
export default function ImageGenProgress({ queue, summary, images, sessionId, onView, onRetry, onCancel, onClear }) {
  const [collapsed, setCollapsed] = useState(false);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!summary.running) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [summary.running > 0]);
  const settled = summary.done + summary.failed + summary.skipped;
  const settledRef = useRef(settled);
  const totalRef = useRef(summary.total);
  useEffect(() => {
    if (settled > settledRef.current || summary.total > totalRef.current) setCollapsed(false);
    settledRef.current = settled;
    totalRef.current = summary.total;
  }, [settled, summary.total]);
  if (!queue.length) return null;

  const mine = summary.unviewed.filter((item) => item.sid === sessionId);
  const progress = `${settled}/${summary.total}`;
  if (collapsed) {
    return (
      <button type="button" className="image-gen-chip" onClick={() => setCollapsed(false)} title="AI 통번역 목록을 펼칩니다">
        {summary.active ? `AI 통번역 중 ${progress}` : mine.length ? `AI 통번역 확인할 결과 ${mine.length}장` : `AI 통번역 ${progress}`}
      </button>
    );
  }
  const title = summary.active
    ? `AI 통번역 중 · ${progress}장 끝남`
    : summary.failed ? `AI 통번역이 끝났습니다 · 완료 ${summary.done}장, 실패 ${summary.failed}장` : `AI 통번역이 끝났습니다 · ${summary.done}장`;
  return (
    <section className={`ocr-batch-toast image-gen-toast${summary.active ? "" : " finished"}`} role="status" aria-label="AI 통번역 대기열">
      <div className="image-gen-head">
        <strong>{title}</strong>
        <button type="button" className="icon-button" onClick={() => setCollapsed(true)} aria-label="AI 통번역 목록 접기" title="작은 칩으로 접습니다. 작업은 계속됩니다.">–</button>
      </div>
      <ul className="image-gen-list">
        {queue.map((item) => {
          const image = item.sid === sessionId ? images.find((img) => img.id === item.id) : null;
          const thumb = item.status === "done" ? image?.final_url || image?.input_url : image?.input_url;
          return (
            <li key={item.key} className={item.status}>
              {thumb ? <img src={thumb} alt="" /> : <span className="image-gen-thumb-empty" />}
              <div>
                <b>{item.name}</b>
                <small title={item.detail || undefined}>
                  <em>{STATUS_LABEL[item.status]}</em>
                  {item.status === "running" ? ` ${clock(now - item.startedAt)}` : ""}
                  {item.status === "done" ? ` ${clock(item.finishedAt - item.startedAt)}${item.viewed ? " · 확인함" : ""}` : ""}
                  {item.detail && item.status !== "done" && item.status !== "queued" ? ` · ${item.detail}` : ""}
                  {!image && item.sid !== sessionId ? " · 다른 프로젝트" : ""}
                </small>
              </div>
              {item.status === "queued" ? <button type="button" onClick={() => onCancel(item)}>취소</button> : null}
              {item.status === "done" && image ? <button type="button" onClick={() => onView(item)}>보기</button> : null}
              {item.status === "failed" ? <button type="button" onClick={() => onRetry(item)}>다시 시도</button> : null}
            </li>
          );
        })}
      </ul>
      {summary.active ? (
        <small>다른 페이지를 편집하거나 통번역을 더 의뢰해도 됩니다.</small>
      ) : (
        <>
          {mine.length ? <p>결과를 확인하시겠어요?</p> : null}
          <div className="ocr-batch-actions">
            {mine.length ? <button type="button" className="primary" onClick={() => onView(mine[0])}>{mine.length > 1 ? `차례로 확인 (${mine.length}장)` : "확인하기"}</button> : null}
            {mine.length ? <button type="button" onClick={() => setCollapsed(true)}>나중에</button> : <button type="button" onClick={onClear}>목록 닫기</button>}
          </div>
        </>
      )}
    </section>
  );
}
