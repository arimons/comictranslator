// 수동 Edge 박스끼리의 겹침 판정과 교체 헬퍼.
// 모서리나 테두리 근처가 살짝 겹치는 정도는 두 박스를 모두 유지하고,
// 같은 영역을 다시 그렸다고 볼 만큼 크게 겹치거나 명시적으로 지정한 boxId만 교체한다.

export const EDGE_BOX_REPLACE_OVERLAP = 0.3;

export function rectsOverlap(a, b) {
  return a[0] < b[0] + b[2] && a[0] + a[2] > b[0] && a[1] < b[1] + b[3] && a[1] + a[3] > b[1];
}

export function rectIntersectionArea(a, b) {
  const w = Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0]);
  const h = Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1]);
  return w > 0 && h > 0 ? w * h : 0;
}

export function rectMinOverlapRatio(a, b) {
  const areaA = Math.max(0, a[2]) * Math.max(0, a[3]);
  const areaB = Math.max(0, b[2]) * Math.max(0, b[3]);
  const minArea = Math.min(areaA, areaB);
  if (minArea <= 0) return 0;
  return rectIntersectionArea(a, b) / minArea;
}

export function edgeWallRect(items) {
  const points = [];
  (items || []).forEach((item) => {
    const line = item.line || item.polyline;
    if (!Array.isArray(line) || line.length < 2) return;
    [line[0], line[line.length - 1]].forEach((point) => {
      if (Array.isArray(point) && point.length >= 2) points.push([Number(point[0]), Number(point[1])]);
    });
  });
  if (!points.length) return null;
  const xs = points.map((point) => point[0]).filter(Number.isFinite);
  const ys = points.map((point) => point[1]).filter(Number.isFinite);
  if (!xs.length || !ys.length) return null;
  const x1 = Math.min(...xs);
  const y1 = Math.min(...ys);
  const x2 = Math.max(...xs);
  const y2 = Math.max(...ys);
  return [x1, y1, x2 - x1, y2 - y1];
}

export function shouldReplaceEdgeBox(existingRect, nextRect, replaceOverlap = EDGE_BOX_REPLACE_OVERLAP) {
  if (!existingRect || !nextRect) return false;
  if (existingRect[2] <= 0 || existingRect[3] <= 0) {
    // 선분 형태의 단일 벽(loose wall)은 사각형 면적이 0이므로 중심점이 새 박스 안에 있을 때만 교체한다.
    const cx = existingRect[0] + existingRect[2] / 2;
    const cy = existingRect[1] + existingRect[3] / 2;
    return cx >= nextRect[0] && cx <= nextRect[0] + nextRect[2]
      && cy >= nextRect[1] && cy <= nextRect[1] + nextRect[3];
  }
  return rectMinOverlapRatio(existingRect, nextRect) >= replaceOverlap;
}

export function removeOverlappingEdgeBoxes(existingWalls, nextRect, options = {}) {
  const { replaceBoxId = null, replaceOverlap = EDGE_BOX_REPLACE_OVERLAP } = options;
  const byBox = new Map();
  const loose = [];
  (existingWalls || []).forEach((item) => {
    if (item.box_id) {
      if (!byBox.has(item.box_id)) byBox.set(item.box_id, []);
      byBox.get(item.box_id).push(item);
    } else {
      loose.push(item);
    }
  });
  const keepBoxIds = new Set();
  byBox.forEach((items, boxId) => {
    if (replaceBoxId && boxId === replaceBoxId) return;
    const rect = edgeWallRect(items);
    if (!rect || !shouldReplaceEdgeBox(rect, nextRect, replaceOverlap)) keepBoxIds.add(boxId);
  });
  const keepLoose = loose.filter((item) => {
    const rect = edgeWallRect([item]);
    return !rect || !shouldReplaceEdgeBox(rect, nextRect, replaceOverlap);
  });
  return [
    ...Array.from(byBox.entries()).filter(([boxId]) => keepBoxIds.has(boxId)).flatMap(([, items]) => items),
    ...keepLoose,
  ];
}
