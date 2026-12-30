import { useEffect, useRef, useState } from "react";
import RegionTypeBadge from "./RegionTypeBadge.jsx";

// 글자 입히기 탭의 대사 리스트. 읽는 순서로 고정하고 행마다 원문·번역·검수 상태·경고를 함께 보여 준다.
// 검수 상태는 번역문과 함께 저장되므로 번역이 바뀌면 자동으로 미검수로 돌아간다(App의 dialogueRows).
export const DIALOGUE_STATUS_LABEL = { none: "미검수", ok: "확인", ask: "질문" };
export const DIALOGUE_FILTERS = [
  ["all", "전체"],
  ["none", "미검수"],
  ["ask", "질문"],
  ["warn", "경고"],
];

export function dialogueFilterMatches(row, filter) {
  if (filter === "warn") return row.warnings.length > 0;
  if (filter === "all") return true;
  return row.status === filter;
}

// 가로로 놓는 카드는 폭이 좁으므로 말풍선 모양에 맞춘 줄바꿈을 풀어 한 문장으로 잇는다.
export function joinDialogueLines(text, separator = " ") {
  return String(text || "").split(/\s*\n\s*/).filter(Boolean).join(separator);
}

// horizontal이면 카드를 가로로 놓고 머리줄은 그 위에 고정한다(데스크톱의 아래쪽 대사 목록).
export default function DialogueList({ horizontal = false, rows, selectedKey, extraKeys = [], filter, onFilter, onSelect, onStatus, onNextUnreviewedPage = null }) {
  const activeRef = useRef(null);
  // 원문은 번역 검수에만 쓰고 글자 입히기 편집에서는 가치가 낮아 기본으로 숨긴다. 켠 상태는 브라우저에 기억한다.
  const [showOriginal, setShowOriginal] = useState(() => {
    // 원문은 기본으로 보인다. 사용자가 끈 경우만 기억한다(키를 새로 바꿔 예전 저장값은 무시).
    try { return window.localStorage.getItem("comic-translator-dialogue-original-v2") !== "0"; } catch { return true; }
  });
  function toggleOriginal() {
    setShowOriginal((current) => {
      const next = !current;
      try { window.localStorage.setItem("comic-translator-dialogue-original-v2", next ? "1" : "0"); } catch { /* 저장소를 못 쓰면 이번 화면에서만 유지 */ }
      return next;
    });
  }
  const visible = rows.filter((row) => dialogueFilterMatches(row, filter));
  const okCount = rows.filter((row) => row.status === "ok").length;
  const askCount = rows.filter((row) => row.status === "ask").length;
  const warnCount = rows.filter((row) => row.warnings.length > 0).length;

  // 선택한 대사를 목록 안에서만 보이게 한다. scrollIntoView는 페이지까지 굴려서,
  // 휴대폰 화면(패널이 캔버스 아래에 있음)에서는 박스를 누르는 순간 캔버스가 밀려 올라간다.
  // 목록이 스스로 스크롤하지 않는 배치(세로로 든 태블릿)에서는 패널을 굴리지 않아 편집 양식이 그대로 보인다.
  useEffect(() => {
    const row = activeRef.current;
    if (row && horizontal) {
      const cards = row.parentElement;
      const cardsRect = cards.getBoundingClientRect();
      const rect = row.getBoundingClientRect();
      if (rect.left < cardsRect.left) cards.scrollLeft -= cardsRect.left - rect.left;
      else if (rect.right > cardsRect.right) cards.scrollLeft += rect.right - cardsRect.right;
      return;
    }
    const box = row?.closest(".dialogue-list");
    if (!box || box.scrollHeight <= box.clientHeight) return;
    const overflowY = getComputedStyle(box).overflowY;
    if (overflowY !== "auto" && overflowY !== "scroll") return;
    const rowRect = row.getBoundingClientRect();
    const boxRect = box.getBoundingClientRect();
    if (rowRect.top < boxRect.top) box.scrollTop -= boxRect.top - rowRect.top;
    else if (rowRect.bottom > boxRect.bottom) box.scrollTop += rowRect.bottom - boxRect.bottom;
  }, [selectedKey]);

  const cards = visible.length ? visible.map((row) => {
    const active = row.rid === selectedKey;
    const grouped = extraKeys.includes(row.rid);
    return (
      <div
        key={row.rid}
        ref={active ? activeRef : null}
        className={`dialogue-row status-${row.status} ${active ? "active" : ""} ${grouped ? "grouped" : ""}`}
        onClick={(event) => onSelect(row.rid, event)}
      >
        <div className="dialogue-row-head">
          <strong>{row.label}</strong>
          <RegionTypeBadge region={row.region} />
          {row.fontSize ? (
            <span
              className={`dialogue-size${row.fontSizeManual ? " manual" : ""}`}
              title={row.fontSizeManual ? `수동 지정 글자 크기: ${row.fontSize}pt` : `자동 배치 글자 크기: ${row.fontSize}pt`}
            >
              {row.fontSize}pt
            </span>
          ) : null}
          {row.warnings.map((warning) => <span key={warning} className="dialogue-warning">{warning}</span>)}
          <span className="dialogue-status-actions" onClick={(event) => event.stopPropagation()}>
            <button type="button" className={row.status === "ok" ? "active ok" : ""} onClick={() => onStatus(row.rid, "ok")} title="확인 (Y)">확인</button>
            <button type="button" className={row.status === "ask" ? "active ask" : ""} onClick={() => onStatus(row.rid, "ask")} title="질문 표시 (Q)">질문</button>
          </span>
        </div>
        {showOriginal ? <p className="dialogue-original" lang="ja">{(horizontal ? joinDialogueLines(row.original, "") : row.original) || "원문 없음"}</p> : null}
        <p className="dialogue-translation">{(horizontal ? joinDialogueLines(row.translation) : row.translation) || "번역 없음"}</p>
      </div>
    );
  }) : <div className="empty compact-empty">{rows.length ? "조건에 맞는 대사가 없습니다" : "이 페이지에는 아직 번역한 대사가 없습니다"}</div>;

  return (
    <div className={`dialogue-list${horizontal ? " horizontal" : ""}`}>
      <div className="dialogue-list-head">
        <strong>대사 {okCount}/{rows.length}</strong>
        {askCount ? <span className="dialogue-ask-count">질문 {askCount}</span> : null}
        {warnCount ? <span className="dialogue-warn-count">경고 {warnCount}</span> : null}
        <div className="dialogue-filters" role="group" aria-label="대사 필터">
          {DIALOGUE_FILTERS.map(([id, label]) => (
            <button key={id} type="button" className={filter === id ? "active" : ""} onClick={() => onFilter(id)}>{label}</button>
          ))}
        </div>
        <button type="button" className={`dialogue-original-toggle ${showOriginal ? "active" : ""}`} onClick={toggleOriginal} title="대사 리스트에 일본어 원문을 함께 보입니다">원문 {showOriginal ? "숨기기" : "보기"}</button>
        {onNextUnreviewedPage ? (
          <button type="button" className="dialogue-next-page-btn" onClick={onNextUnreviewedPage} title="질문 표시가 있거나 아직 수동 검토 완료되지 않은 다음 페이지로 이동합니다">다음 검수 →</button>
        ) : null}
      </div>
      {horizontal ? <div className="dialogue-cards">{cards}</div> : cards}
    </div>
  );
}
