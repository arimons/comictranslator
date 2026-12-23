import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import useDialogFocus from "./hooks/useDialogFocus.js";

function fmtElapsed(seconds) {
  const sec = Math.max(0, Math.round(seconds));
  return sec < 60 ? `${sec}초` : `${Math.floor(sec / 60)}분 ${sec % 60}초`;
}

// Schedule-Manager의 회의록 생성 진행 팝업 패턴을 따르는 실시간 작업 진행 창.
// 단계·경과 시간·최근 서버 로그를 보여 주며, 창을 닫아도 작업은 서버에서 계속된다.
export default function TaskProgressModal({ task, open, onHide, onClose, onAction }) {
  const [now, setNow] = useState(Date.now());
  const dialogRef = useDialogFocus(Boolean(open && task));

  useEffect(() => {
    if (!task?.running) return undefined;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [task?.running, task?.startedAt]);

  useEffect(() => {
    if (!open || !task) return undefined;
    const onKey = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        if (task.running) onHide?.();
        else onClose?.();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, task?.running, onHide, onClose]);

  if (!open || !task) return null;

  const elapsedSec = ((task.running ? now : task.finishedAt || now) - (task.startedAt || now)) / 1000;
  const steps = task.steps || [];
  const currentIdx = steps.findIndex((step) => step.id === task.stage);
  const recentLogs = (task.logs || []).slice(-4);
  const dismiss = () => (task.running ? onHide?.() : onClose?.());

  return createPortal(
    <div className="task-progress-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) dismiss(); }}>
      <section ref={dialogRef} className="task-progress-dialog" role="dialog" aria-modal="true" aria-labelledby="task-progress-title">
        <div className="task-progress-body">
          {task.running ? (
            <span className="task-spinner" aria-hidden="true" />
          ) : task.error ? (
            <span className="task-state-icon error" aria-hidden="true">!</span>
          ) : (
            <span className="task-state-icon done" aria-hidden="true">✓</span>
          )}
          <div className="task-progress-content">
            <h2 id="task-progress-title">{task.title}</h2>
            <p className="task-progress-meta">
              {task.subtitle ? `${task.subtitle} · ` : ""}
              {task.running ? `${fmtElapsed(elapsedSec)} 경과` : `소요 ${fmtElapsed(elapsedSec)}`}
            </p>
            {steps.length ? (
              <ol className="task-progress-steps">
                {steps.map((step, index) => {
                  const isDone = !task.running && !task.error
                    ? true
                    : currentIdx >= 0 && index < currentIdx;
                  const isActive = task.running && (currentIdx === index || (currentIdx < 0 && index === 0));
                  return (
                    <li key={step.id} className={isDone ? "done" : isActive ? "on" : ""}>
                      {step.label}
                    </li>
                  );
                })}
              </ol>
            ) : null}
            {recentLogs.length ? (
              <ul className="task-progress-logs">
                {recentLogs.map((line, index) => <li key={`${index}-${line}`}>{line}</li>)}
              </ul>
            ) : null}
            {task.error ? <p className="task-progress-error" role="alert">{task.error}</p> : null}
            {task.running ? (
              <p className="task-progress-hint">창을 닫아도 작업은 서버에서 계속됩니다. 상단 ‘진행 중’ 표시를 누르면 다시 열 수 있습니다.</p>
            ) : task.note ? (
              <p className="task-progress-hint">{task.note}</p>
            ) : null}
          </div>
        </div>
        <div className="task-progress-actions">
          {!task.running && task.actionLabel && onAction ? (
            <button type="button" className="primary" onClick={onAction}>{task.actionLabel}</button>
          ) : null}
          <button type="button" className={task.running ? "" : "primary"} onClick={dismiss}>
            {task.running ? "백그라운드로 숨기기" : "닫기"}
          </button>
        </div>
      </section>
    </div>,
    document.body,
  );
}
