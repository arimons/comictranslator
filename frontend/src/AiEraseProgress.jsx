import { useEffect, useRef, useState } from "react";
import { clock } from "./ImageGenProgress.jsx";

const STATUS_LABEL = { queued: "대기", running: "만드는 중", done: "완료", failed: "실패" };
const AUTO_CLOSE_MS = 6000;

// AI 지우개·효과음 다시 그리기 진행 카드. AI 통번역 카드(ImageGenProgress)와 같은 자리에 같은 모양으로 쌓인다.
// 결과를 이미 화면에서 본 작업만 남으면 잠시 뒤 저절로 닫힌다. 실패했거나 보지 않은 결과가 있으면 남는다.
export default function AiEraseProgress({ items, summary, images, sessionId, onView, onRetry, onClear }) {
  const [collapsed, setCollapsed] = useState(false);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!summary.running) return undefined;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [summary.running > 0]);
  const settled = summary.done + summary.failed;
  // 새로 의뢰했거나 하나가 끝나면 접어 두었어도 펼친다.
  const seenRef = useRef("");
  useEffect(() => {
    const seen = `${summary.total}:${settled}`;
    if (seen !== seenRef.current) setCollapsed(false);
    seenRef.current = seen;
  }, [summary.total, settled]);
  const allViewed = items.length > 0 && items.every((item) => item.status === "done" && item.viewed);
  useEffect(() => {
    if (!allViewed) return undefined;
    const timer = window.setTimeout(onClear, AUTO_CLOSE_MS);
    return () => window.clearTimeout(timer);
  }, [allViewed]);
  if (!items.length) return null;

  const progress = `${settled}/${summary.total}`;
  if (collapsed) {
    return (
      <button type="button" className="image-gen-chip" onClick={() => setCollapsed(false)} title="AI 그림 작업 목록을 펼칩니다">
        {summary.active ? `AI 그림 작업 중 ${progress}` : `AI 그림 작업 ${progress}`}
      </button>
    );
  }
  return (
    <section className={`ocr-batch-toast image-gen-toast${summary.active ? "" : " finished"}`} role="status" aria-label="AI 그림 작업">
      <div className="image-gen-head">
        <strong>{summary.active ? `AI 그림 작업 중 · ${progress}건 끝남` : summary.failed ? `AI 그림 작업이 끝났습니다 · 실패 ${summary.failed}건` : "AI 그림 작업이 끝났습니다"}</strong>
        <button type="button" className="icon-button" onClick={() => setCollapsed(true)} aria-label="AI 그림 작업 목록 접기" title="작은 칩으로 접습니다. 작업은 계속됩니다.">–</button>
      </div>
      <ul className="image-gen-list">
        {items.map((item) => {
          const image = item.sid === sessionId ? images.find((img) => img.id === item.id) : null;
          return (
            <li key={item.key} className={item.status}>
              {image?.input_url ? <img src={image.input_url} alt="" /> : <span className="image-gen-thumb-empty" />}
              <div>
                <b title={item.label}>{item.label}</b>
                <small title={item.detail || undefined}>
                  <em>{STATUS_LABEL[item.status]}</em>
                  {item.status === "running" ? ` ${clock(now - item.startedAt)}` : ""}
                  {item.status === "done" ? ` ${clock(item.tookMs)}` : ""}
                  {` · ${item.name}`}
                  {item.sid !== sessionId ? " · 다른 프로젝트" : ""}
                  {item.detail ? ` · ${item.detail}` : ""}
                </small>
              </div>
              {item.status === "done" && image && !item.viewed ? <button type="button" onClick={() => onView(item)}>보기</button> : null}
              {item.status === "failed" ? <button type="button" onClick={() => onRetry(item)}>다시 시도</button> : null}
            </li>
          );
        })}
      </ul>
      {summary.active
        ? <small>다른 페이지로 옮겨도 계속되고, 끝나면 저절로 적용됩니다.</small>
        : <div className="ocr-batch-actions"><button type="button" onClick={onClear}>목록 닫기</button></div>}
    </section>
  );
}
