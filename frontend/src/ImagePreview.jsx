import { useEffect, useRef, useState } from "react";
import { readStored, writeStored } from "./storage.js";

// 파일은 같고 수정 시각(v=)만 바뀐 주소인지. 편집 결과를 반영할 때 이전 이미지를 남겨 깜박임을 막는 데 쓴다.
const withoutVersion = (url) => String(url || "").replace(/([?&])v=\d+&?/, "$1").replace(/[?&]$/, "");

const SYNC_VIEW_KEY = "ct.previewSyncView";

// marks: 이미지 위에 겹쳐 표시할 영역 [{ id, rect: [x, y, w, h], maskUrl, kind, label }]. 좌표는 원본 픽셀 기준이다.
// maskUrl(rect 크기 흑백 PNG, 흰색=표시할 곳)이 있으면 그 모양만 반투명 색으로, 없으면 rect 테두리만 그린다.
// layerBaseSrc + layerOverlaySrc가 주어지면 마스크 레이어 투명도(0~100%)를 조절해 원본과 비파괴 비교할 수 있다.
// restoreShapes + restoreSrc: 아직 적용 전인 삭제 영역 자리에 원본(restoreSrc)을 먼저 덮어 보여 준다.
// syncView: 편집 캔버스(EditorCanvas) 뷰포트 상태. 동기화가 켜져 있으면 캔버스 확대/이동에 맞춰 미리보기도 같은 위치를 따라간다.
// compareBeforeSrc: 분할 비교(Before/After)에서 왼쪽에 겹쳐 보여 줄 기준 이미지(보통 원본).
export default function ImagePreview({
  src,
  marks = null,
  layerBaseSrc = null,
  layerOverlaySrc = null,
  restoreShapes = null,
  restoreSrc = null,
  syncView = null,
  compareBeforeSrc = null,
}) {
  const host = useRef(null);
  const imageRef = useRef(null);
  const dragPanRef = useRef(null);
  const splitDragRef = useRef(false);
  const [size, setSize] = useState({ width: 1, height: 1 });
  const [loaded, setLoaded] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [mode, setMode] = useState("fit");
  const [manualScale, setManualScale] = useState(1);
  const [layerOpacity, setLayerOpacity] = useState(100);
  const [syncEnabled, setSyncEnabled] = useState(() => readStored(SYNC_VIEW_KEY, true, (v) => typeof v === "boolean"));
  const [splitCompare, setSplitCompare] = useState(false);
  const [splitPercent, setSplitPercent] = useState(50);
  const [panning, setPanning] = useState(false);

  const hasLayerBlend = Boolean(layerBaseSrc && layerOverlaySrc);
  const blendActive = hasLayerBlend && layerOpacity < 100;
  const effectiveSrc = blendActive ? layerBaseSrc : src;
  const canSplitCompare = Boolean(compareBeforeSrc && effectiveSrc && withoutVersion(compareBeforeSrc) !== withoutVersion(effectiveSrc));
  const splitActive = splitCompare && canSplitCompare;
  const requestSrc = effectiveSrc && attempt ? `${effectiveSrc}${effectiveSrc.includes("?") ? "&" : "?"}preview_retry=${attempt}` : effectiveSrc;
  // 같은 파일의 새 버전을 불러오는 동안은 이전 이미지를 그대로 보여 준다(확대·스크롤 유지).
  const stale = loaded && loaded.src !== requestSrc && !loaded.error && loaded.width && withoutVersion(loaded.src) === withoutVersion(requestSrc) ? loaded : null;
  const image = loaded?.src === requestSrc ? loaded : stale || { width: 0, height: 0 };
  const prevSrcRef = useRef(requestSrc);

  function readImage(node) {
    if (node?.naturalWidth) setLoaded({ src: requestSrc, width: node.naturalWidth, height: node.naturalHeight });
  }

  useEffect(() => {
    if (withoutVersion(prevSrcRef.current) !== withoutVersion(requestSrc)) setMode("fit");
    prevSrcRef.current = requestSrc;
    const node = imageRef.current;
    if (node?.complete) readImage(node);
  }, [requestSrc]);

  useEffect(() => {
    if (!hasLayerBlend) setLayerOpacity(100);
  }, [hasLayerBlend]);

  useEffect(() => {
    if (!canSplitCompare) setSplitCompare(false);
  }, [canSplitCompare]);

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setSize({ width: entry.contentRect.width, height: entry.contentRect.height }));
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);

  const fit = Math.min((size.width - 20) / Math.max(image.width, 1), (size.height - 20) / Math.max(image.height, 1));
  const syncedMode = Boolean(syncEnabled && syncView && image.width > 0);
  let syncedScale = fit;
  if (syncedMode && syncView.mode !== "fit" && syncView.scale > 0 && syncView.imageWidth > 0 && syncView.hostWidth > 0) {
    // 캔버스에서 보이는 가로 폭 비율을 미리보기 패널 폭에 맞춰 확대 배율을 계산한다.
    const ratio = (size.width - 20) / Math.max(1, syncView.hostWidth);
    syncedScale = Math.max(fit, Math.min(4, syncView.scale * (syncView.imageWidth / image.width) * Math.max(0.5, ratio)));
  }
  const scale = Math.max(
    0.02,
    syncedMode
      ? (syncView.mode === "fit" ? fit : syncedScale)
      : (mode === "fit" ? fit : mode === "width" ? (size.width - 20) / Math.max(image.width, 1) : manualScale),
  );

  // 캔버스 시점 동기화가 켜져 있고 수동 확대 상태일 때, 캔버스 중심점과 같은 이미지 좌표가 미리보기 중앙에 오도록 스크롤한다.
  useEffect(() => {
    if (!syncedMode || syncView.mode === "fit" || !host.current || !image.width) return;
    const scroller = host.current;
    const centerImgX = (syncView.hostWidth / 2 - syncView.x) / Math.max(0.001, syncView.scale);
    const centerImgY = (syncView.hostHeight / 2 - syncView.y) / Math.max(0.001, syncView.scale);
    const normX = centerImgX / Math.max(1, syncView.imageWidth);
    const normY = centerImgY / Math.max(1, syncView.imageHeight);
    const targetX = normX * image.width * scale - scroller.clientWidth / 2 + 10;
    const targetY = normY * image.height * scale - scroller.clientHeight / 2 + 10;
    scroller.scrollLeft = Math.max(0, targetX);
    scroller.scrollTop = Math.max(0, targetY);
  }, [syncedMode, syncView?.scale, syncView?.x, syncView?.y, syncView?.mode, scale, image.width, image.height]);

  // Ctrl/Cmd + 휠(트랙패드 핀치 포함)로 커서 기준 확대/축소
  const scaleRef = useRef(scale);
  scaleRef.current = scale;
  const syncEnabledRef = useRef(syncEnabled);
  syncEnabledRef.current = syncEnabled;
  const fitRef = useRef(fit);
  fitRef.current = fit;
  useEffect(() => {
    const el = host.current;
    if (!el) return undefined;
    const onWheel = (event) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      if (syncEnabledRef.current) {
        setSyncEnabled(false);
        writeStored(SYNC_VIEW_KEY, false);
      }
      const curScale = scaleRef.current;
      const clampedDelta = Math.max(-25, Math.min(25, event.deltaY));
      const factor = Math.exp(-clampedDelta * 0.01);
      const minScale = Math.max(0.02, fitRef.current);
      const nextScale = Math.min(4, Math.max(minScale, curScale * factor));
      const rect = el.getBoundingClientRect();
      const pointerX = event.clientX - rect.left;
      const pointerY = event.clientY - rect.top;
      const ratio = nextScale / curScale;
      const nextScrollLeft = (el.scrollLeft + pointerX) * ratio - pointerX;
      const nextScrollTop = (el.scrollTop + pointerY) * ratio - pointerY;
      setManualScale(nextScale);
      setMode("manual");
      requestAnimationFrame(() => {
        el.scrollLeft = Math.max(0, nextScrollLeft);
        el.scrollTop = Math.max(0, nextScrollTop);
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  function toggleSync() {
    setSyncEnabled((cur) => {
      const next = !cur;
      writeStored(SYNC_VIEW_KEY, next);
      return next;
    });
  }

  function onScrollerPointerDown(event) {
    if (event.button !== 0 || splitDragRef.current) return;
    if (event.target.closest?.(".preview-split-handle, button, input")) return;
    const el = host.current;
    if (!el) return;
    if (el.scrollWidth <= el.clientWidth + 2 && el.scrollHeight <= el.clientHeight + 2) return;
    event.preventDefault();
    dragPanRef.current = { x: event.clientX, y: event.clientY, left: el.scrollLeft, top: el.scrollTop };
    setPanning(true);
    const onMove = (moveEvt) => {
      const d = dragPanRef.current;
      if (!d || !host.current) return;
      host.current.scrollLeft = d.left - (moveEvt.clientX - d.x);
      host.current.scrollTop = d.top - (moveEvt.clientY - d.y);
    };
    const onUp = () => {
      dragPanRef.current = null;
      setPanning(false);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  }

  function startSplitDrag(event) {
    event.preventDefault();
    event.stopPropagation();
    const stack = event.currentTarget.parentElement;
    if (!stack) return;
    splitDragRef.current = true;
    const update = (clientX) => {
      const rect = stack.getBoundingClientRect();
      if (!rect.width) return;
      const pct = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
      setSplitPercent(pct);
    };
    update(event.clientX);
    const onMove = (moveEvt) => update(moveEvt.clientX);
    const onUp = () => {
      splitDragRef.current = false;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  }

  const percent = Math.round(scale * 100);
  const sliderMin = Math.max(2, Math.min(10, Math.floor(fit * 100)));
  const statusText = !effectiveSrc ? "이미지 없음" : image.error ? "불러오기 실패" : image.width ? `${percent}%` : "불러오는 중";
  const imgW = image.width * scale;
  const imgH = image.height * scale;

  return <div className="scalable-preview">
    <div className="image-view-controls" aria-label="비교 이미지 확대">
      <input
        type="range"
        min={sliderMin}
        max="400"
        step="1"
        value={Math.min(400, Math.max(sliderMin, percent))}
        disabled={!image.width}
        aria-label="비교 이미지 배율"
        title="비교 이미지 배율 (핀치·⌘+휠 확대, 드래그 이동 가능)"
        onChange={(event) => {
          if (syncEnabled) { setSyncEnabled(false); writeStored(SYNC_VIEW_KEY, false); }
          setManualScale(Number(event.target.value) / 100);
          setMode("manual");
        }}
      />
      <span className="zoom-value">{statusText}</span>
      {!syncedMode && mode !== "fit" && image.width ? <button type="button" onClick={() => setMode("fit")} title="패널에 전체가 보이게 맞춥니다 (더블클릭)">맞춤</button> : null}
      {syncView ? (
        <button
          type="button"
          className={`preview-tool-toggle${syncEnabled ? " active" : ""}`}
          aria-pressed={syncEnabled}
          onClick={toggleSync}
          title={syncEnabled ? "캔버스 확대·이동과 시점 동기화 켜짐 (끄면 독립 조작)" : "캔버스 확대·이동에 맞춰 같은 위치를 자동 확대합니다"}
        >
          시점 연동
        </button>
      ) : null}
      {canSplitCompare ? (
        <button
          type="button"
          className={`preview-tool-toggle${splitActive ? " active" : ""}`}
          aria-pressed={splitActive}
          onClick={() => setSplitCompare((v) => !v)}
          title="원본(좌)과 현재 비교 이미지(우)를 분할선으로 겹쳐 비교합니다"
        >
          원본 분할
        </button>
      ) : null}
      {hasLayerBlend && !splitActive ? (
        <label className="preview-layer-opacity" title="마스킹 레이어 투명도를 조절해 원본 선화 침범 여부를 확인합니다">
          <span>마스크 {layerOpacity}%</span>
          <input
            type="range"
            min="0"
            max="100"
            step="5"
            value={layerOpacity}
            onChange={(event) => setLayerOpacity(Number(event.target.value))}
          />
        </label>
      ) : null}
    </div>
    <div
      className={`scalable-preview-scroll${panning ? " is-panning" : ""}`}
      ref={host}
      onPointerDown={onScrollerPointerDown}
      onDoubleClick={(event) => {
        if (event.target.closest?.(".preview-split-handle")) return;
        setMode("fit");
      }}
    >
      {image.error ? <div className="empty" role="status">미리보기를 불러오지 못했습니다. <button onClick={() => setAttempt((n) => n + 1)}>다시 불러오기</button></div> : null}
      {stale ? <img key={stale.src} src={stale.src} alt="현재 페이지 비교 이미지" style={{ width: imgW, height: imgH }} /> : null}
      {effectiveSrc ? <div className="preview-mark-stack" style={image.width && !stale ? { width: imgW, height: imgH } : undefined}>
        <img key={requestSrc} ref={imageRef} src={requestSrc} alt="현재 페이지 비교 이미지" onLoad={(event) => readImage(event.currentTarget)}
          onError={() => setLoaded({ src: requestSrc, width: 0, height: 0, error: true })}
          style={image.width && !stale ? { width: imgW, height: imgH } : { display: "none" }} />
        {blendActive && !splitActive && image.width && !stale && !image.error && layerOpacity > 0 ? (
          <img
            src={layerOverlaySrc}
            alt="비파괴 마스킹 레이어"
            className="preview-cleaning-layer"
            style={{ width: imgW, height: imgH, opacity: layerOpacity / 100 }}
          />
        ) : null}
        {restoreSrc && restoreShapes?.length && image.width && !stale && !image.error ? (
          <svg className="preview-restore-layer" width={imgW} height={imgH}
            viewBox={`0 0 ${image.width} ${image.height}`} aria-hidden="true">
            <defs>
              <clipPath id="preview-restore-clip">
                {restoreShapes.map((shape, index) => (Array.isArray(shape.points) && shape.points.length > 2
                  ? <polygon key={index} points={shape.points.map((pt) => pt.join(",")).join(" ")} />
                  : Array.isArray(shape.rect) ? <rect key={index} x={shape.rect[0]} y={shape.rect[1]} width={shape.rect[2]} height={shape.rect[3]} /> : null))}
              </clipPath>
            </defs>
            <image href={restoreSrc} x="0" y="0" width={image.width} height={image.height} clipPath="url(#preview-restore-clip)" preserveAspectRatio="none" />
          </svg>
        ) : null}
        {image.width && !stale && !image.error ? (marks || []).filter((mark) => Array.isArray(mark?.rect) && mark.rect.length === 4).map((mark) => {
          const [x, y, w, h] = mark.rect.map(Number);
          const maskStyle = mark.maskUrl ? { WebkitMaskImage: `url("${mark.maskUrl}")`, maskImage: `url("${mark.maskUrl}")` } : null;
          const box = (rect) => ({ left: rect[0] * scale, top: rect[1] * scale, width: rect[2] * scale, height: rect[3] * scale });
          if (Array.isArray(mark.frameRect) && mark.frameRect.length === 4) {
            return <div key={mark.id}>
              {maskStyle ? <div className={`preview-mark preview-mark-area ${mark.kind || ""}`} style={box([x, y, w, h])}><div className="preview-mark-fill" style={maskStyle} /></div> : null}
              <div className={`preview-mark ${mark.kind || ""}`} style={box(mark.frameRect.map(Number))}>
                {mark.label ? <span className="preview-mark-tag">{mark.label}</span> : null}
              </div>
            </div>;
          }
          return <div key={mark.id} className={`preview-mark ${mark.kind || ""}`} style={box([x, y, w, h])}>
            {maskStyle ? <div className="preview-mark-fill" style={maskStyle} /> : null}
            {mark.label ? <span className="preview-mark-tag">{mark.label}</span> : null}
          </div>;
        }) : null}
        {splitActive && image.width && !stale && !image.error ? (
          <>
            <img
              src={compareBeforeSrc}
              alt="원본 비교 오버레이"
              className="preview-split-before"
              style={{ width: imgW, height: imgH, clipPath: `inset(0 ${100 - splitPercent}% 0 0)` }}
            />
            <div
              className="preview-split-handle"
              style={{ left: `${splitPercent}%` }}
              onPointerDown={startSplitDrag}
              role="slider"
              aria-label="원본과 결과 분할 비교 위치"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(splitPercent)}
              title="좌우로 끌어 원본(좌)과 결과(우)를 비교하세요"
            >
              <span className="preview-split-grip" aria-hidden="true">↔</span>
            </div>
          </>
        ) : null}
      </div> : <div className="empty">비교 이미지 없음</div>}
    </div>
  </div>;
}
