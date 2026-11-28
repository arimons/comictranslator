import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "./lib.js";

const MIN_CROP_SIZE = 32;
const MIN_SPLIT_SIDE = 32;

function clampRect(rect, width, height) {
  if (!width || !height) return [0, 0, 0, 0];
  let [x, y, w, h] = rect.map((v) => Math.round(Number(v) || 0));
  x = Math.max(0, Math.min(width - MIN_CROP_SIZE, x));
  y = Math.max(0, Math.min(height - MIN_CROP_SIZE, y));
  w = Math.max(MIN_CROP_SIZE, Math.min(width - x, w));
  h = Math.max(MIN_CROP_SIZE, Math.min(height - y, h));
  return [x, y, w, h];
}

// 편집기 안에서 현재 페이지의 여백을 자르거나(크롭), 가로 펼침을 오른쪽→왼쪽 두 쪽으로 나눈다(분할).
// 외부 원본 파일은 수정하지 않고 프로젝트 소유 PNG로 저장하며, 기존 작업 좌표/CV도 함께 이어받는다.
export default function PageCropModal({ open, sessionId, image, onClose, onCropped, onSplit }) {
  const [mode, setMode] = useState("crop"); // "crop" | "split"
  const [loading, setLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState(null);
  const [rect, setRect] = useState([0, 0, 0, 0]);
  const [splitX, setSplitX] = useState(0);
  const [preserveWork, setPreserveWork] = useState(true);
  const stageImgRef = useRef(null);
  const dragRef = useRef(null);

  useEffect(() => {
    if (!open || !sessionId || !image?.id) return undefined;
    let alive = true;
    setLoading(true);
    setError("");
    setInfo(null);
    setPreserveWork(true);
    api("/api/page/crop-suggest", {
      method: "POST",
      body: JSON.stringify({ session_id: sessionId, image_id: image.id }),
    })
      .then((res) => {
        if (!alive) return;
        setInfo(res);
        const nextRect = clampRect(res.rect || [0, 0, res.width, res.height], res.width, res.height);
        setRect(nextRect);
        setSplitX(Math.round(nextRect[0] + nextRect[2] / 2));
        // 여백이 없고 가로로 넓은 페이지면 바로 '두 쪽으로 나누기' 탭을 제안한다.
        const isWide = res.width / Math.max(res.height || 1, 1) >= 1.25;
        setMode(!res.has_margin && isWide ? "split" : "crop");
      })
      .catch((err) => {
        if (alive) setError(String(err?.message || err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => { alive = false; };
  }, [open, sessionId, image?.id]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event) => {
      if (event.key === "Escape" && !applying) {
        event.preventDefault();
        event.stopPropagation();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, applying, onClose]);

  useEffect(() => {
    function onMove(event) {
      const drag = dragRef.current;
      if (!drag || !info) return;
      const imgEl = stageImgRef.current;
      if (!imgEl) return;
      const box = imgEl.getBoundingClientRect();
      if (!box.width || !box.height) return;
      if (drag.mode === "split") {
        const rawX = Math.round(((event.clientX - box.left) / box.width) * info.width);
        const [rx, _ry, rw] = drag.bounds;
        setSplitX(Math.max(rx + MIN_SPLIT_SIDE, Math.min(rx + rw - MIN_SPLIT_SIDE, rawX)));
        return;
      }
      const dx = ((event.clientX - drag.startX) / box.width) * info.width;
      const dy = ((event.clientY - drag.startY) / box.height) * info.height;
      let [x1, y1, x2, y2] = drag.startEdges;
      const { mode: dMode } = drag;
      if (dMode === "move") {
        const w = x2 - x1;
        const h = y2 - y1;
        const nx = Math.max(0, Math.min(info.width - w, Math.round(x1 + dx)));
        const ny = Math.max(0, Math.min(info.height - h, Math.round(y1 + dy)));
        setRect([nx, ny, w, h]);
        return;
      }
      if (dMode.includes("w")) x1 = Math.max(0, Math.min(x2 - MIN_CROP_SIZE, Math.round(x1 + dx)));
      if (dMode.includes("e")) x2 = Math.min(info.width, Math.max(x1 + MIN_CROP_SIZE, Math.round(x2 + dx)));
      if (dMode.includes("n")) y1 = Math.max(0, Math.min(y2 - MIN_CROP_SIZE, Math.round(y1 + dy)));
      if (dMode.includes("s")) y2 = Math.min(info.height, Math.max(y1 + MIN_CROP_SIZE, Math.round(y2 + dy)));
      setRect([x1, y1, x2 - x1, y2 - y1]);
    }
    function onUp() {
      dragRef.current = null;
    }
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, [info]);

  if (!open || !image) return null;

  const width = info?.width || image.width || 0;
  const height = info?.height || image.height || 0;
  const [cx, cy, cw, ch] = width && height ? clampRect(rect, width, height) : [0, 0, 0, 0];
  const leftMargin = cx;
  const topMargin = cy;
  const rightMargin = Math.max(0, width - (cx + cw));
  const bottomMargin = Math.max(0, height - (cy + ch));
  const cropChanged = Boolean(width && height && (cx > 0 || cy > 0 || cw < width || ch < height));

  const minSplit = cx + MIN_SPLIT_SIDE;
  const maxSplit = Math.max(minSplit, cx + cw - MIN_SPLIT_SIDE);
  const clampedSplitX = width ? Math.max(minSplit, Math.min(maxSplit, Math.round(splitX || (cx + cw / 2)))) : 0;
  const canSplit = Boolean(width && cw >= MIN_SPLIT_SIDE * 2 + 2);
  const leftHalfW = Math.max(0, clampedSplitX - cx);
  const rightHalfW = Math.max(0, (cx + cw) - clampedSplitX);
  const hasExistingWork = Boolean(image.final_url || image.has_integrated_json || image.has_analysis || image.restore_patch_count);

  function updateMargin(side, rawValue) {
    if (!width || !height) return;
    const val = Math.max(0, Math.round(Number(rawValue) || 0));
    let x1 = cx;
    let y1 = cy;
    let x2 = cx + cw;
    let y2 = cy + ch;
    if (side === "left") x1 = Math.min(x2 - MIN_CROP_SIZE, val);
    if (side === "right") x2 = Math.max(x1 + MIN_CROP_SIZE, width - val);
    if (side === "top") y1 = Math.min(y2 - MIN_CROP_SIZE, val);
    if (side === "bottom") y2 = Math.max(y1 + MIN_CROP_SIZE, height - val);
    const next = clampRect([x1, y1, x2 - x1, y2 - y1], width, height);
    setRect(next);
    setSplitX((curr) => Math.max(next[0] + MIN_SPLIT_SIDE, Math.min(next[0] + next[2] - MIN_SPLIT_SIDE, curr)));
  }

  function startDrag(dragMode, event) {
    event.preventDefault();
    event.stopPropagation();
    dragRef.current = {
      mode: dragMode,
      startX: event.clientX,
      startY: event.clientY,
      startEdges: [cx, cy, cx + cw, cy + ch],
      bounds: [cx, cy, cw, ch],
    };
  }

  function clickStageToMoveSplit(event) {
    if (mode !== "split" || !info || !stageImgRef.current) return;
    const box = stageImgRef.current.getBoundingClientRect();
    if (!box.width) return;
    const rawX = Math.round(((event.clientX - box.left) / box.width) * info.width);
    setSplitX(Math.max(minSplit, Math.min(maxSplit, rawX)));
  }

  async function applyCrop() {
    if (!cropChanged || applying) return;
    setApplying(true);
    setError("");
    try {
      const result = await api("/api/page/crop", {
        method: "POST",
        body: JSON.stringify({ session_id: sessionId, image_id: image.id, rect: [cx, cy, cw, ch] }),
      });
      onCropped?.(result);
      onClose?.();
    } catch (err) {
      setError(String(err?.message || err));
    } finally {
      setApplying(false);
    }
  }

  async function applySplit() {
    if (!canSplit || applying) return;
    setApplying(true);
    setError("");
    try {
      const result = await api("/api/page/split", {
        method: "POST",
        body: JSON.stringify({
          session_id: sessionId,
          image_id: image.id,
          split_x: clampedSplitX,
          crop_rect: cropChanged ? [cx, cy, cw, ch] : null,
          preserve_work: preserveWork,
        }),
      });
      onSplit?.(result);
      onClose?.();
    } catch (err) {
      setError(String(err?.message || err));
    } finally {
      setApplying(false);
    }
  }

  const pctLeft = width ? (cx / width) * 100 : 0;
  const pctTop = height ? (cy / height) * 100 : 0;
  const pctWidth = width ? (cw / width) * 100 : 100;
  const pctHeight = height ? (ch / height) * 100 : 100;
  const pctSplit = width ? (clampedSplitX / width) * 100 : 50;

  return createPortal(
    <div className="page-crop-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !applying) onClose?.(); }}>
      <section className="page-crop-dialog" role="dialog" aria-modal="true" aria-labelledby="page-crop-title">
        <header className="page-crop-head">
          <div className="page-crop-head-main">
            <div>
              <h2 id="page-crop-title">페이지 자르기 · 분할 · {image.name || image.id}</h2>
              <p className="page-crop-sub">
                {mode === "split"
                  ? "분할선을 클릭하거나 드래그해 오른쪽(1쪽) → 왼쪽(2쪽) 순서로 두 페이지로 나눕니다."
                  : (info?.reason || "좌우·상하 여백을 자동 감지하거나 테두리를 드래그해 자릅니다.")}
              </p>
            </div>
            <div className="page-crop-mode-tabs" role="tablist" aria-label="정리 방식">
              <button type="button" role="tab" aria-selected={mode === "crop"} className={mode === "crop" ? "active" : ""} onClick={() => setMode("crop")} disabled={applying}>여백 자르기</button>
              <button type="button" role="tab" aria-selected={mode === "split"} className={mode === "split" ? "active" : ""} onClick={() => setMode("split")} disabled={applying || !canSplit}>두 쪽으로 나누기</button>
            </div>
          </div>
          <button type="button" className="icon-button" onClick={onClose} disabled={applying} aria-label="닫기">×</button>
        </header>

        <div className="page-crop-stage">
          {loading ? (
            <div className="page-crop-loading">이미지를 분석하는 중…</div>
          ) : (
            <div className={`page-crop-frame${mode === "split" ? " split-mode" : ""}`} onClick={clickStageToMoveSplit}>
              <img ref={stageImgRef} src={info?.input_url || image.input_url} alt={image.name || ""} draggable={false} />
              {width && height ? (
                <>
                  <div className="page-crop-shade" style={{ left: 0, top: 0, width: "100%", height: `${pctTop}%` }} />
                  <div className="page-crop-shade" style={{ left: 0, top: `${pctTop + pctHeight}%`, width: "100%", height: `${Math.max(0, 100 - pctTop - pctHeight)}%` }} />
                  <div className="page-crop-shade" style={{ left: 0, top: `${pctTop}%`, width: `${pctLeft}%`, height: `${pctHeight}%` }} />
                  <div className="page-crop-shade" style={{ left: `${pctLeft + pctWidth}%`, top: `${pctTop}%`, width: `${Math.max(0, 100 - pctLeft - pctWidth)}%`, height: `${pctHeight}%` }} />
                  {mode === "crop" ? (
                    <div
                      className="page-crop-box"
                      style={{ left: `${pctLeft}%`, top: `${pctTop}%`, width: `${pctWidth}%`, height: `${pctHeight}%` }}
                      onPointerDown={(e) => startDrag("move", e)}
                    >
                      {["nw", "n", "ne", "e", "se", "s", "sw", "w"].map((dir) => (
                        <span
                          key={dir}
                          className={`page-crop-handle handle-${dir}`}
                          onPointerDown={(e) => startDrag(dir, e)}
                        />
                      ))}
                    </div>
                  ) : (
                    <>
                      <div
                        className="page-crop-box split-outline"
                        style={{ left: `${pctLeft}%`, top: `${pctTop}%`, width: `${pctWidth}%`, height: `${pctHeight}%` }}
                      />
                      <span className="page-split-badge left" style={{ left: `${pctLeft + (pctSplit - pctLeft) / 2}%`, top: `${pctTop + 4}%` }}>2쪽 (왼쪽)</span>
                      <span className="page-split-badge right" style={{ left: `${pctSplit + (pctLeft + pctWidth - pctSplit) / 2}%`, top: `${pctTop + 4}%` }}>1쪽 (오른쪽)</span>
                      <div
                        className="page-split-line"
                        style={{ left: `${pctSplit}%`, top: `${pctTop}%`, height: `${pctHeight}%` }}
                        onPointerDown={(e) => startDrag("split", e)}
                        onClick={(e) => e.stopPropagation()}
                        title="좌우로 드래그해 분할 위치를 조절합니다"
                      >
                        <span className="page-split-grip" aria-hidden="true">⇄</span>
                      </div>
                    </>
                  )}
                </>
              ) : null}
            </div>
          )}
        </div>

        <div className="page-crop-controls">
          {mode === "crop" ? (
            <>
              <div className="page-crop-margins">
                <label>좌 여백(px)<input type="number" min="0" max={Math.max(0, width - MIN_CROP_SIZE)} value={leftMargin} onChange={(e) => updateMargin("left", e.target.value)} disabled={loading || applying} /></label>
                <label>우 여백(px)<input type="number" min="0" max={Math.max(0, width - MIN_CROP_SIZE)} value={rightMargin} onChange={(e) => updateMargin("right", e.target.value)} disabled={loading || applying} /></label>
                <label>상 여백(px)<input type="number" min="0" max={Math.max(0, height - MIN_CROP_SIZE)} value={topMargin} onChange={(e) => updateMargin("top", e.target.value)} disabled={loading || applying} /></label>
                <label>하 여백(px)<input type="number" min="0" max={Math.max(0, height - MIN_CROP_SIZE)} value={bottomMargin} onChange={(e) => updateMargin("bottom", e.target.value)} disabled={loading || applying} /></label>
              </div>
              <div className="page-crop-presets">
                <button
                  type="button"
                  disabled={loading || applying || !info?.has_margin}
                  onClick={() => {
                    if (!info?.rect) return;
                    const next = clampRect(info.rect, width, height);
                    setRect(next);
                    setSplitX(Math.round(next[0] + next[2] / 2));
                  }}
                  title="감지된 균일 여백(회색·흰색·검정)을 자동으로 맞춥니다"
                >여백 자동 맞춤</button>
                <button
                  type="button"
                  disabled={loading || applying || !cropChanged}
                  onClick={() => { setRect([0, 0, width, height]); setSplitX(Math.round(width / 2)); }}
                >전체 복원</button>
                <span className="page-crop-summary">
                  {width && height ? `${width} × ${height} → ${cw} × ${ch}` : "-"}
                </span>
              </div>
              <p className="page-crop-note">외부 원본 파일은 건드리지 않습니다. 이미 작업한 영역·번역·AI 지우기·최종 이미지의 좌표도 함께 맞춰 유지합니다.</p>
            </>
          ) : (
            <>
              <div className="page-split-controls">
                <label className="page-split-input">
                  <span>분할 위치 X (px)</span>
                  <input
                    type="number"
                    min={minSplit}
                    max={maxSplit}
                    value={clampedSplitX}
                    onChange={(e) => setSplitX(Math.max(minSplit, Math.min(maxSplit, Math.round(Number(e.target.value) || minSplit))))}
                    disabled={loading || applying}
                  />
                </label>
                <button
                  type="button"
                  disabled={loading || applying}
                  onClick={() => setSplitX(Math.round(cx + cw / 2))}
                >정중앙 ({Math.round(cx + cw / 2)}px)</button>
                {info?.has_margin && !cropChanged ? (
                  <button
                    type="button"
                    disabled={loading || applying}
                    onClick={() => {
                      const next = clampRect(info.rect, width, height);
                      setRect(next);
                      setSplitX(Math.round(next[0] + next[2] / 2));
                    }}
                  >좌우 여백 빼고 나누기</button>
                ) : cropChanged ? (
                  <button
                    type="button"
                    disabled={loading || applying}
                    onClick={() => { setRect([0, 0, width, height]); setSplitX(Math.round(width / 2)); }}
                  >여백 포함 전체로 나누기</button>
                ) : null}
                <span className="page-crop-summary">
                  1쪽(오른쪽) {rightHalfW}×{ch} · 2쪽(왼쪽) {leftHalfW}×{ch}
                </span>
              </div>
              {hasExistingWork ? (
                <label className="page-split-preserve">
                  <input type="checkbox" checked={preserveWork} onChange={(e) => setPreserveWork(e.target.checked)} disabled={applying} />
                  <span>기존 작업 결과(지우기·영역·번역·최종 이미지)도 양쪽으로 나눠 유지 <small>(체크 해제 시 CV만 재사용해 새로 분석)</small></span>
                </label>
              ) : null}
              <p className="page-crop-note">외부 원본 파일은 건드리지 않으며, <code>{image.id}_p01_R.png</code>(오른쪽) · <code>{image.id}_p02_L.png</code>(왼쪽) 두 쪽으로 교체됩니다. 기존 CV가 있으면 Cloud Vision 재호출 없이 잘라 재사용합니다.</p>
            </>
          )}
          {error ? <p className="page-crop-error" role="alert">{error}</p> : null}
        </div>

        <footer className="page-crop-actions">
          <button type="button" onClick={onClose} disabled={applying}>취소</button>
          {mode === "crop" ? (
            <button type="button" className="primary" onClick={applyCrop} disabled={loading || applying || !cropChanged}>
              {applying ? "자르는 중…" : "자르기 적용"}
            </button>
          ) : (
            <button type="button" className="primary" onClick={applySplit} disabled={loading || applying || !canSplit}>
              {applying ? "나누는 중…" : "두 쪽으로 분할"}
            </button>
          )}
        </footer>
      </section>
    </div>,
    document.body,
  );
}
