import { useEffect, useRef, useState } from "react";
import { areaAt } from "./sfxAreas.js";

// 효과음 다시 그리기 창의 왼쪽: 쪽 위를 드래그해 효과음 위치를 직접 지정한다(효과음은 영역 R로 잘 잡히지 않아서).
// 지정한 곳은 오른쪽 목록의 같은 번호 칸과 짝이다. 사각형 안을 클릭하면 그 칸을 고른다.
// 좌표는 원본 이미지 화소 기준 [x, y, w, h]로 돌려준다.
const MIN_SIDE = 8;
const TAG_ROOM = 0.04; // 쪽 맨 위에 붙은 사각형은 이름표를 안쪽에 둔다(바깥에 두면 잘린다)

export default function AreaPicker({ imageUrl, areas, selectedId, maxCount, onAdd, onSelect, onRemove, onNatural }) {
  const imgRef = useRef(null);
  const [natural, setNatural] = useState(null);
  const [drag, setDrag] = useState(null);
  const [zoom, setZoom] = useState(false);
  const full = areas.length >= maxCount;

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
    const rect = rectOf(drag).map(Math.round);
    setDrag(null);
    if (rect[2] >= MIN_SIDE && rect[3] >= MIN_SIDE) {
      if (!full) onAdd(rect);
      return;
    }
    const hit = areaAt(areas, drag.x0, drag.y0);
    if (hit) onSelect(hit.id);
  }

  const rectOf = (d) => [Math.min(d.x0, d.x1), Math.min(d.y0, d.y1), Math.abs(d.x1 - d.x0), Math.abs(d.y1 - d.y0)];
  const pct = (rect) => natural ? {
    left: `${(rect[0] / natural.w) * 100}%`, top: `${(rect[1] / natural.h) * 100}%`,
    width: `${(rect[2] / natural.w) * 100}%`, height: `${(rect[3] / natural.h) * 100}%`,
  } : {};

  return (
    <div className="area-picker">
      <div className="area-picker-bar">
        <span>{full ? `한 번에 ${maxCount}곳까지 지정할 수 있습니다.` : "효과음을 하나씩 드래그해 감싸세요."}</span>
        <button type="button" onClick={() => setZoom(!zoom)} aria-pressed={zoom}>{zoom ? "맞춤" : "확대"}</button>
      </div>
      <div className={`area-picker-view${zoom ? " zoom" : ""}`}>
        <div className="area-picker-stage" onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={() => setDrag(null)}>
          <img ref={imgRef} src={imageUrl} alt="원본 페이지" draggable={false}
            onLoad={(event) => {
              const size = { w: event.currentTarget.naturalWidth, h: event.currentTarget.naturalHeight };
              setNatural(size);
              onNatural(size);
            }} />
          {natural ? areas.map((area, index) => (
            <div key={area.id} className={`area-picker-box${area.id === selectedId ? " selected" : ""}${area.rect[1] < natural.h * TAG_ROOM ? " tag-inside" : ""}`} style={pct(area.rect)}>
              <span className="area-picker-tag" onPointerDown={(event) => event.stopPropagation()}>
                <button type="button" onClick={() => onSelect(area.id)}>{index + 1}{area.korean.trim() ? ` ${area.korean.trim()}` : ""}</button>
                <button type="button" aria-label={`${index + 1}번 빼기`} onClick={() => onRemove(area.id)}>×</button>
              </span>
            </div>
          )) : null}
          {drag && !full ? <div className="area-picker-box drawing" style={pct(rectOf(drag))} /> : null}
        </div>
      </div>
    </div>
  );
}
