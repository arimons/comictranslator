import { useEffect, useRef, useState } from "react";

// 효과음 다시 그리기 확인 창에서 쪽 위에 사각형을 그려 위치를 지정한다(효과음은 영역 R로 잘 잡히지 않아서).
// 드래그로 사각형을 더하고, 번호 옆 ×로 뺀다. 좌표는 원본 이미지 화소 기준 [x, y, w, h]로 돌려준다.
// 원본을 확대해 보려면 '확대'로 두 배 크기로 바꾸고 스크롤한다.
const MIN_SIDE = 8;

export default function AreaPicker({ imageUrl, areas, onChange }) {
  const imgRef = useRef(null);
  const [natural, setNatural] = useState(null);
  const [drag, setDrag] = useState(null);
  const [zoom, setZoom] = useState(false);

  useEffect(() => { setNatural(null); }, [imageUrl]);

  // 화면 좌표 → 원본 좌표
  function toImage(event) {
    const box = imgRef.current.getBoundingClientRect();
    const sx = natural.w / box.width;
    const sy = natural.h / box.height;
    return {
      x: Math.max(0, Math.min(natural.w, (event.clientX - box.left) * sx)),
      y: Math.max(0, Math.min(natural.h, (event.clientY - box.top) * sy)),
    };
  }

  function onPointerDown(event) {
    if (!natural || event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const p = toImage(event);
    setDrag({ x0: p.x, y0: p.y, x1: p.x, y1: p.y });
  }

  function onPointerMove(event) {
    if (!drag) return;
    const p = toImage(event);
    setDrag({ ...drag, x1: p.x, y1: p.y });
  }

  function onPointerUp() {
    if (!drag) return;
    const rect = [Math.min(drag.x0, drag.x1), Math.min(drag.y0, drag.y1), Math.abs(drag.x1 - drag.x0), Math.abs(drag.y1 - drag.y0)].map(Math.round);
    setDrag(null);
    if (rect[2] >= MIN_SIDE && rect[3] >= MIN_SIDE) onChange([...areas, { rect }]);
  }

  const pct = (rect) => natural ? {
    left: `${(rect[0] / natural.w) * 100}%`, top: `${(rect[1] / natural.h) * 100}%`,
    width: `${(rect[2] / natural.w) * 100}%`, height: `${(rect[3] / natural.h) * 100}%`,
  } : {};
  const dragRect = drag ? [Math.min(drag.x0, drag.x1), Math.min(drag.y0, drag.y1), Math.abs(drag.x1 - drag.x0), Math.abs(drag.y1 - drag.y0)] : null;

  return (
    <div className="area-picker">
      <div className="area-picker-bar">
        <span>효과음 위를 드래그해 사각형으로 지정하세요. 한 효과음이 떨어져 있으면(예: 「ギ」와 「ン」) 여러 개 그립니다.</span>
        <button type="button" onClick={() => setZoom(!zoom)} aria-pressed={zoom}>{zoom ? "맞춤" : "확대"}</button>
        {areas.length ? <button type="button" onClick={() => onChange([])}>모두 지우기</button> : null}
      </div>
      <div className={`area-picker-view${zoom ? " zoom" : ""}`}>
        <div className="area-picker-stage" onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp}>
          <img ref={imgRef} src={imageUrl} alt="원본 페이지" draggable={false}
            onLoad={(event) => setNatural({ w: event.currentTarget.naturalWidth, h: event.currentTarget.naturalHeight })} />
          {areas.map((area, index) => (
            <div key={`${area.rect.join(",")}-${index}`} className="area-picker-box" style={pct(area.rect)}>
              <span className="area-picker-tag">
                {index + 1}{area.text ? ` ${area.text}` : ""}
                <button type="button" aria-label={`${index + 1}번 사각형 빼기`} onPointerDown={(event) => event.stopPropagation()}
                  onClick={() => onChange(areas.filter((_, i) => i !== index))}>×</button>
              </span>
            </div>
          ))}
          {dragRect ? <div className="area-picker-box drawing" style={pct(dragRect)} /> : null}
        </div>
      </div>
    </div>
  );
}
