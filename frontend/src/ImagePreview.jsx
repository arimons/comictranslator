import { useEffect, useRef, useState } from "react";

// 파일은 같고 수정 시각(v=)만 바뀐 주소인지. 편집 결과를 반영할 때 이전 이미지를 남겨 깜박임을 막는 데 쓴다.
const withoutVersion = (url) => String(url || "").replace(/([?&])v=\d+&?/, "$1").replace(/[?&]$/, "");

// marks: 이미지 위에 겹쳐 표시할 영역 [{ id, rect: [x, y, w, h], maskUrl, kind, label }]. 좌표는 원본 픽셀 기준이다.
// maskUrl(rect 크기 흑백 PNG, 흰색=표시할 곳)이 있으면 그 모양만 반투명 색으로, 없으면 rect 테두리만 그린다.
// layerBaseSrc + layerOverlaySrc가 주어지면 마스크 레이어 투명도(0~100%)를 조절해 원본과 비파괴 비교할 수 있다.
// restoreShapes + restoreSrc: 아직 적용 전인 삭제 영역 자리에 원본(restoreSrc)을 먼저 덮어 보여 준다.
// 도형은 원본 픽셀 좌표의 { points: [[x, y], ...] } 또는 { rect: [x, y, w, h] }. 적용이 끝나면 실제 결과로 바뀐다.
export default function ImagePreview({ src, marks = null, layerBaseSrc = null, layerOverlaySrc = null, restoreShapes = null, restoreSrc = null }) {
  const host = useRef(null);
  const imageRef = useRef(null);
  const [size, setSize] = useState({ width: 1, height: 1 });
  const [loaded, setLoaded] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [mode, setMode] = useState("fit");
  const [manualScale, setManualScale] = useState(1);
  const [layerOpacity, setLayerOpacity] = useState(100);
  const hasLayerBlend = Boolean(layerBaseSrc && layerOverlaySrc);
  const blendActive = hasLayerBlend && layerOpacity < 100;
  const effectiveSrc = blendActive ? layerBaseSrc : src;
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
    // 캐시된 이미지의 onLoad가 effect보다 먼저 와도 치수를 지우지 않는다.
    // 빠른 페이지 전환에서도 이미 로드된 치수를 복원한다.
    const node = imageRef.current;
    if (node?.complete) readImage(node);
  }, [requestSrc]);
  useEffect(() => {
    if (!hasLayerBlend) setLayerOpacity(100);
  }, [hasLayerBlend]);
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setSize({ width: entry.contentRect.width, height: entry.contentRect.height }));
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);
  const fit = Math.min((size.width - 20) / Math.max(image.width, 1), (size.height - 20) / Math.max(image.height, 1));
  const scale = Math.max(.02, mode === "fit" ? fit : mode === "width" ? (size.width - 20) / Math.max(image.width, 1) : manualScale);
  // 기본은 전체 맞춤. 비율은 좌측 하단 슬라이더로 조절하고, 맞춤에서 벗어나면 "맞춤" 버튼으로 되돌린다.
  const percent = Math.round(scale * 100);
  const sliderMin = Math.max(2, Math.min(10, Math.floor(fit * 100)));
  const statusText = !effectiveSrc ? "이미지 없음" : image.error ? "불러오기 실패" : image.width ? `${percent}%` : "불러오는 중";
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
        title="비교 이미지 배율"
        onChange={(event) => { setManualScale(Number(event.target.value) / 100); setMode("manual"); }}
      />
      <span className="zoom-value">{statusText}</span>
      {mode !== "fit" && image.width ? <button type="button" onClick={() => setMode("fit")} title="패널에 전체가 보이게 맞춥니다">맞춤</button> : null}
      {hasLayerBlend ? (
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
    <div className="scalable-preview-scroll" ref={host}>
      {image.error ? <div className="empty" role="status">미리보기를 불러오지 못했습니다. <button onClick={() => setAttempt((n) => n + 1)}>다시 불러오기</button></div> : null}
      {stale ? <img key={stale.src} src={stale.src} alt="현재 페이지 비교 이미지" style={{ width: image.width * scale, height: image.height * scale }} /> : null}
      {effectiveSrc ? <div className="preview-mark-stack" style={image.width && !stale ? { width: image.width * scale, height: image.height * scale } : undefined}>
        <img key={requestSrc} ref={imageRef} src={requestSrc} alt="현재 페이지 비교 이미지" onLoad={(event) => readImage(event.currentTarget)}
          onError={() => setLoaded({ src: requestSrc, width: 0, height: 0, error: true })}
          style={image.width && !stale ? { width: image.width * scale, height: image.height * scale } : { display: "none" }} />
        {blendActive && image.width && !stale && !image.error && layerOpacity > 0 ? (
          <img
            src={layerOverlaySrc}
            alt="비파괴 마스킹 레이어"
            className="preview-cleaning-layer"
            style={{ width: image.width * scale, height: image.height * scale, opacity: layerOpacity / 100 }}
          />
        ) : null}
        {restoreSrc && restoreShapes?.length && image.width && !stale && !image.error ? (
          <svg className="preview-restore-layer" width={image.width * scale} height={image.height * scale}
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
            // 칠하기는 마스크 범위(rect)에, 점선 테두리·이름표는 실제 영역(frameRect)에 따로 그린다.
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
      </div> : <div className="empty">비교 이미지 없음</div>}
    </div>
  </div>;
}
