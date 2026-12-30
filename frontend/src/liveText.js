// 편집 중 글자를 최종 렌더러가 그린 그림으로 보여 줄 때 쓰는 좌표 계산(pipeline/live_text.py와 짝).

// 세로쓰기 커서·선택·누른 자리. carets는 글자 자리마다 [열 가운데 x, y](쪽 좌표)이다.
export function liveVerticalGeometry(live, { scale, dx, dy }, fallbackFont) {
  const font = (live.font_size || fallbackFont) * scale;
  const points = live.carets.map(([x, y]) => [x * scale + dx, y * scale + dy]);
  // 새 그림이 오기 전에 글이 길어졌으면 마지막 자리를 쓴다.
  const pointAt = (offset) => points[Math.max(0, Math.min(points.length - 1, offset))];
  return {
    caretAt(offset) {
      const point = pointAt(offset);
      return point ? { left: point[0] - font / 2, top: point[1], width: font } : null;
    },
    offsetAt(x, y) {
      let best = 0;
      let bestDistance = Infinity;
      points.forEach(([px, py], index) => {
        // 먼저 가까운 열을 고르고 그 열에서 가까운 자리를 고른다.
        const distance = Math.max(0, Math.abs(px - x) - font / 2) * 1000 + Math.abs(py - y);
        if (distance < bestDistance) { best = index; bestDistance = distance; }
      });
      return best;
    },
    selectionRects(start, end) {
      const rects = [];
      for (let i = start; i < end && i + 1 < points.length; i += 1) {
        const [x, y] = points[i];
        const [nextX, nextY] = points[i + 1];
        if (nextX === x && nextY > y) rects.push({ left: x - font / 2, top: y, width: font, height: nextY - y });
      }
      return rects;
    },
  };
}

// 가로쓰기 커서·선택·누른 자리·위아래 이동. carets는 글자 자리마다 [x, 위쪽 y, 높이](쪽 좌표)이다.
export function liveHorizontalGeometry(live, { scale, dx, dy }) {
  const points = live.carets.map(([x, y, height]) => ({ left: x * scale + dx, top: y * scale + dy, height: height * scale }));
  const caretAt = (offset) => points[Math.max(0, Math.min(points.length - 1, offset))] || null;
  const nearestInRow = (top, x) => {
    let best = 0;
    let bestDistance = Infinity;
    points.forEach((point, index) => {
      // 빈 줄은 다음 줄 첫 글자와 자리가 같다. 같으면 글자가 있는 뒤쪽을 고른다.
      const distance = Math.abs(point.left - x);
      if (point.top === top && distance <= bestDistance) { best = index; bestDistance = distance; }
    });
    return best;
  };
  const rows = [...new Map(points.map((point) => [point.top, point])).values()].sort((a, b) => a.top - b.top);
  return {
    caretAt,
    offsetAt(x, y) {
      const middle = (row) => Math.abs(row.top + row.height / 2 - y);
      return nearestInRow(rows.reduce((best, row) => (middle(row) < middle(best) ? row : best)).top, x);
    },
    offsetVertical(offset, step) {
      const point = caretAt(offset);
      const row = rows[rows.findIndex((item) => item.top === point.top) + step];
      return row ? nearestInRow(row.top, point.left) : null;
    },
    selectionRects(start, end) {
      const rects = [];
      for (let i = start; i < end && i + 1 < points.length; i += 1) {
        const from = points[i];
        const to = points[i + 1];
        if (to.top !== from.top || to.left <= from.left) continue;
        const last = rects[rects.length - 1];
        if (last && last.top === from.top) last.width = to.left - last.left;
        else rects.push({ left: from.left, top: from.top, width: to.left - from.left, height: from.height });
      }
      return rects;
    },
  };
}
