import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import DialogueList, { joinDialogueLines } from "./DialogueList.jsx";

const OPEN_DELAY_MS = 200; // 스쳐 지나갈 때는 열지 않는다
const CLOSE_DELAY_MS = 150; // 줄에서 목록으로 옮겨 가는 사이에 닫히지 않게 한다

// 데스크톱 글자 입히기의 상태 줄에 놓는 대사 줄. 평소에는 고른 대사 한 줄만 보이고,
// 마우스를 올리면 목록이 위로 열린다. 누르면 열린 채로 고정한다.
export default function DialogueDock({ rows, selectedKey, onStatus, onNextUnreviewedPage, ...listProps }) {
  const [hovered, setHovered] = useState(false);
  const [pinned, setPinned] = useState(false);
  const timerRef = useRef(null);
  useEffect(() => () => window.clearTimeout(timerRef.current), []);

  function hover(next) {
    window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => setHovered(next), next ? OPEN_DELAY_MS : CLOSE_DELAY_MS);
  }

  const open = hovered || pinned;
  const current = rows.find((row) => row.rid === String(selectedKey));
  const okCount = rows.filter((row) => row.status === "ok").length;
  const askCount = rows.filter((row) => row.status === "ask").length;
  const warnCount = rows.filter((row) => row.warnings.length > 0).length;

  return (
    <div className="dialogue-dock">
      <div className="dialogue-dock-trigger" onPointerEnter={() => hover(true)} onPointerLeave={() => hover(false)}>
        <button type="button" className={`dialogue-dock-toggle${pinned ? " active" : ""}`} aria-expanded={open}
          onClick={() => { window.clearTimeout(timerRef.current); setHovered(false); setPinned(!pinned); }}
          title={pinned ? "대사 목록 닫기" : "대사 목록을 열어 두기 (마우스를 올리면 잠깐 열립니다)"}>
          <span aria-hidden="true">{open ? "▾" : "▴"}</span> 대사 {okCount}/{rows.length}
        </button>
        {askCount ? <span className="dialogue-ask-count">질문 {askCount}</span> : null}
        {warnCount ? <span className="dialogue-warn-count">경고 {warnCount}</span> : null}
        {current ? (
          <span className="dialogue-dock-current">
            <strong>{current.label}</strong>
            <span lang="ja">{joinDialogueLines(current.original, "") || "원문 없음"}</span>
            <span className="dialogue-dock-translation">{joinDialogueLines(current.translation) || "번역 없음"}</span>
          </span>
        ) : <span className="dialogue-dock-current">박스를 고르면 대사가 보입니다</span>}
      </div>
      {current ? (
        <span className="dialogue-status-actions">
          <button type="button" className={current.status === "ok" ? "active ok" : ""} onClick={() => onStatus(current.rid, "ok")} title="확인 (Y)">확인</button>
          <button type="button" className={current.status === "ask" ? "active ask" : ""} onClick={() => onStatus(current.rid, "ask")} title="질문 표시 (Q)">질문</button>
        </span>
      ) : null}
      <button type="button" className="dialogue-next-page-btn" onClick={onNextUnreviewedPage} title="질문 표시가 있거나 아직 수동 검토 완료되지 않은 다음 페이지로 이동합니다">다음 검수 →</button>
      {/* 작업 칸(그리드 1열)의 폭에 맞추려고 앱 바로 아래에 그린다 */}
      {open ? createPortal(
        <div className="dialogue-drawer" onPointerEnter={() => hover(true)} onPointerLeave={() => hover(false)}>
          <DialogueList horizontal rows={rows} selectedKey={selectedKey} onStatus={onStatus} {...listProps} />
        </div>,
        document.querySelector(".app.workspace-mode") || document.body,
      ) : null}
    </div>
  );
}
