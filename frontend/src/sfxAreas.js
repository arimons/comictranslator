// 효과음 다시 그리기의 지정 목록. 한 항목이 '쪽 위 사각형 하나 = 그 자리에 그릴 한국어 하나'다. 화면 없이 테스트하려고 분리했다.
export const MAX_SFX_AREAS = 8; // 서버 AREA_MAX_RECTS와 같은 값

export function newSfxArea(id, rect) {
  return { id, rect: rect.map(Math.round), korean: "", original: "", layout: "" };
}

export function patchArea(areas, id, changes) {
  return areas.map((area) => (area.id === id ? { ...area, ...changes } : area));
}

// 겹친 곳을 클릭하면 더 작은 사각형을 고른다(큰 사각형 안의 작은 효과음도 고를 수 있게).
export function areaAt(areas, x, y) {
  return areas
    .filter(({ rect: [ax, ay, w, h] }) => x >= ax && x <= ax + w && y >= ay && y <= ay + h)
    .sort((a, b) => a.rect[2] * a.rect[3] - b.rect[2] * b.rect[3])[0] || null;
}

// 서버에 보내는 모양. 사각형과 글이 한 묶음이라 순서가 어긋나지 않는다.
export function toRequestAreas(areas) {
  return areas.map((area) => ({
    rect: area.rect, korean: area.korean.trim(), original: area.original.trim(), layout: area.layout.trim(),
  }));
}
