// 고른 박스 옆에 띄우는 빠른 크기 막대의 자리를 고른다. 사각형은 모두 [x, y, w, h]이고 같은 좌표계다.

const EDGE = 6;

function overlapArea(a, b) {
  const w = Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0]);
  const h = Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1]);
  return w > 0 && h > 0 ? w * h : 0;
}

// 기울인 박스를 감싸는 사각형
export function rotatedBounds([x, y, w, h], angleDeg = 0) {
  const rad = (Number(angleDeg) || 0) * Math.PI / 180;
  if (!rad) return [x, y, w, h];
  const cos = Math.abs(Math.cos(rad));
  const sin = Math.abs(Math.sin(rad));
  const bw = w * cos + h * sin;
  const bh = w * sin + h * cos;
  return [x + (w - bw) / 2, y + (h - bh) / 2, bw, bh];
}

// 세로쓰기 편집 툴바의 가로 자리. 글이 위아래로 길어져도 가리지 않게 박스 오른쪽, 모자라면 왼쪽에 둔다.
// 박스([왼쪽, 오른쪽])를 가리지 않고는 어느 쪽에도 못 놓으면 null. text는 실제 글이 차지하는 [왼쪽, 오른쪽]으로,
// 글이 박스 밖으로 넘치면 화면 안에서 되도록 비켜 놓는다.
export function placeSideToolbar({ box, text = box, width, area, gap }) {
  const [min, max] = area;
  if (box[1] + gap + width <= max) return { side: "right", left: Math.min(Math.max(box[1], text[1]) + gap, max - width) };
  if (box[0] - gap - width >= min) return { side: "left", left: Math.max(Math.min(box[0], text[0]) - gap - width, min) };
  return null;
}

// box: 고른 박스, size: 막대 [w, h], area: 놓을 수 있는 [w, h], gaps: 박스와 띄울 거리 {top, bottom, side}
// blocks: 가리면 안 되는 것(원문 조각·화면 버튼), others: 되도록 피할 다른 대사 박스
export function placeQuickBar({ box, size, area, gaps, blocks = [], others = [] }) {
  const [bx, by, bw, bh] = box;
  const [w, h] = size;
  const clampX = (x) => Math.max(EDGE, Math.min(x, area[0] - w - EDGE));
  const clampY = (y) => Math.max(EDGE, Math.min(y, area[1] - h - EDGE));
  const ys = [by + (bh - h) / 2, by, by + bh - h];
  const xs = [bx + (bw - w) / 2, bx, bx + bw - w];
  const spots = [
    ...ys.map((y) => [bx + bw + gaps.side, y]),
    ...ys.map((y) => [bx - gaps.side - w, y]),
    ...xs.map((x) => [x, by + bh + gaps.bottom]),
    ...xs.map((x) => [x, by - gaps.top - h]),
  ];
  let best = null;
  spots.forEach(([x, y], order) => {
    const rect = [clampX(x), clampY(y), w, h];
    const cost = overlapArea(rect, box) * 1000
      + blocks.reduce((sum, item) => sum + overlapArea(rect, item) * 8, 0)
      + others.reduce((sum, item) => sum + overlapArea(rect, item), 0)
      + order;
    if (!best || cost < best.cost) best = { left: Math.round(rect[0]), top: Math.round(rect[1]), cost };
  });
  // 박스 곁 어디에 놓아도 박스를 가릴 때(박스가 화면을 거의 채울 때)만 화면 아래 가운데로 보낸다.
  if (overlapArea([best.left, best.top, w, h], box) > 0) return { left: Math.round(clampX((area[0] - w) / 2)), top: Math.round(clampY(area[1])) };
  return { left: best.left, top: best.top };
}

// 집중 배치의 도구 창 자리. 박스와 가까운 쪽 쪽 바깥 여백에 놓아 다른 말풍선을 가리지 않는다.
// page: 화면에 보이는 쪽 [x, y, w, h], insetLeft: 왼쪽 세로 도구 자리, sourceWidth는 옆에 둘 원본 조각의 폭(0이면 창 위에 쌓는다)
export function placeFocusPanel({ box, page, area, width, height, insetLeft = 0, insetBottom = EDGE, gap = 8, sourceMin = 84, sourceMax = 200 }) {
  const boxCenter = box[0] + box[2] / 2;
  const rooms = { left: page[0] - gap - insetLeft, right: area[0] - EDGE - (page[0] + page[2] + gap) };
  const near = boxCenter < page[0] + page[2] / 2 ? "left" : "right";
  const far = near === "left" ? "right" : "left";
  const side = [near, far].find((name) => rooms[name] >= width);
  const maxTop = Math.max(EDGE, area[1] - height - insetBottom);
  const top = Math.round(Math.max(EDGE, Math.min(box[1] + (box[3] - height) / 2, maxTop)));
  if (!side) {
    // 확대했거나 창이 좁아 여백이 없으면 박스 반대편 화면 끝에 둔다.
    const edge = boxCenter < area[0] / 2 ? "right" : "left";
    return { side: edge, left: Math.round(edge === "left" ? insetLeft : Math.max(EDGE, area[0] - EDGE - width)), top, sourceWidth: 0 };
  }
  const spare = Math.min(sourceMax, Math.floor(rooms[side] - width));
  const sourceWidth = spare >= sourceMin ? spare : 0;
  return { side, left: Math.round(side === "right" ? page[0] + page[2] + gap : page[0] - gap - width), top, sourceWidth };
}
