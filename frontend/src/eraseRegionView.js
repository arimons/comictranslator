// AI 지우개 확인 창의 영역 그림: 어디까지 잘라 보여 줄지 계산하는 순수 함수. 다른 모듈을 import하지 않는다.
// 선택한 영역, 이미 고른 영역, 가까운 영역(적어도 가장 가까운 하나)을 모두 담고 둘레에 여백을 둔다.
const NEAR_RATIO = 0.15;
const PAD_RATIO = 0.04;

// 돌려주는 값은 원본 화소 기준 [x, y, w, h]. nearby는 가까운 순서이고 각 항목에 gap(사각형 사이 거리)이 있다.
export function eraseRegionView({ width, height, rect, nearby, extraIds, whole = false }) {
  if (whole) return [0, 0, width, height];
  const short = Math.min(width, height);
  const shown = nearby.filter((item, index) => index === 0 || extraIds.includes(item.id) || item.gap <= short * NEAR_RATIO);
  const rects = [rect, ...shown.map((item) => item.rect)];
  const pad = short * PAD_RATIO;
  const x1 = Math.max(0, Math.min(...rects.map((r) => r[0])) - pad);
  const y1 = Math.max(0, Math.min(...rects.map((r) => r[1])) - pad);
  const x2 = Math.min(width, Math.max(...rects.map((r) => r[0] + r[2])) + pad);
  const y2 = Math.min(height, Math.max(...rects.map((r) => r[1] + r[3])) + pad);
  return [x1, y1, x2 - x1, y2 - y1];
}
