import { useEffect, useState } from "react";
import { eraseRegionView } from "./eraseRegionView.js";

// AI 지우개 확인 창에서 본문 그림을 보며 함께 지울 영역을 고른다. 창이 본문을 가려도 영역 번호와 위치를 대조할 수 있게 한다.
export default function EraseRegionPicker({ imageUrl, region, nearby, extraIds, onToggle }) {
  const [natural, setNatural] = useState(null);
  const [whole, setWhole] = useState(false);
  useEffect(() => { setNatural(null); }, [imageUrl]);
  useEffect(() => { setWhole(false); }, [imageUrl, region.id]);

  const view = natural ? eraseRegionView({ width: natural.w, height: natural.h, rect: region.rect, nearby, extraIds, whole }) : null;
  // 번호표와 선은 어떤 배율로 잘라도 화면에서 비슷한 크기로 보이게 한다
  const unit = view ? Math.max(view[2], view[3]) / 100 : 1;

  // 잘라 낸 범위 밖 영역은 그리지 않는다. 번호표만 가장자리에 남아 엉뚱한 곳을 가리키게 된다
  const visible = ({ rect: [x, y, w, h] }) => x < view[0] + view[2] && x + w > view[0] && y < view[1] + view[3] && y + h > view[1];

  function box(item, kind) {
    const [x, y, w, h] = item.rect;
    const label = `R${item.id}`;
    const tagW = unit * (label.length * 2 + 1.6);
    const tagX = Math.min(x, view[0] + view[2] - tagW);
    const tagY = Math.max(view[1], y - unit * 4);
    return (
      <g key={item.id} className={`erase-region ${kind}`} onClick={kind === "target" ? undefined : () => onToggle(item.id)}>
        <title>{kind === "target" ? `${label} 지금 지울 영역` : kind === "picked" ? `${label} 함께 지우기에서 빼기` : `${label} 함께 지우기`}</title>
        <rect className="erase-region-box" x={x} y={y} width={w} height={h} vectorEffect="non-scaling-stroke" />
        <rect className="erase-region-tag" x={tagX} y={tagY} width={tagW} height={unit * 4} />
        <text x={tagX + tagW / 2} y={tagY + unit * 3} fontSize={unit * 3} textAnchor="middle">{label}</text>
      </g>
    );
  }

  return (
    <div className="erase-region-picker">
      <div className="area-picker-bar">
        <span>{nearby.length ? "그림에서 영역을 누르면 함께 지울 영역으로 넣거나 뺍니다." : "이 쪽에는 함께 지울 다른 영역이 없습니다."}</span>
        <button type="button" onClick={() => setWhole(!whole)} aria-pressed={whole}>{whole ? "주변만 보기" : "쪽 전체 보기"}</button>
      </div>
      <img src={imageUrl} alt="" hidden onLoad={(event) => setNatural({ w: event.currentTarget.naturalWidth, h: event.currentTarget.naturalHeight })} />
      {view ? (
        <svg viewBox={view.join(" ")} role="img" aria-label={`R${region.id} 주변 그림`}>
          <image href={imageUrl} x="0" y="0" width={natural.w} height={natural.h} />
          {nearby.filter(visible).map((item) => box(item, extraIds.includes(item.id) ? "picked" : "other"))}
          {box(region, "target")}
        </svg>
      ) : <p className="hint">그림을 불러오는 중…</p>}
    </div>
  );
}
