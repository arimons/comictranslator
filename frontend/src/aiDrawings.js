// AI 그림(파란 박스) 목록. 영역과 따로 고르고 지운다. 쪽의 글자를 한 번에 지운 묶음 조각과 머리글·워터마크는 고를 수 없다.
const PAGE_FIXTURE = /_ai-erase_(title|sitemark)$/;

export function patchMarkRect(patch) {
  // rect는 AI에 보낸 잘라낸 범위라 실제로 바꾼 곳(지정한 효과음 사각형, 영역)이 있으면 그쪽에 그린다.
  return patch.area_rects?.length === 1 ? patch.area_rects[0] : Array.isArray(patch.region_rect) ? patch.region_rect : patch.rect;
}

export function isSelectableDrawing(patch) {
  if (patch.engine !== "ai-erase" || patch.target === "final" || patch.enabled === false || PAGE_FIXTURE.test(patch.job_id || "")) return false;
  return Boolean(patch.region_rect || patch.redraw_text || patch.scope === "area") && Array.isArray(patchMarkRect(patch));
}

export function aiDrawings(patches) {
  return (patches || []).filter(isSelectableDrawing).map((patch) => ({
    id: patch.id, rect: patchMarkRect(patch), text: /[가-힣ㄱ-ㅣ]/.test(patch.redraw_text || "") ? patch.redraw_text : "",
  }));
}

// 실행 취소 차례: 그림을 지운 것과 영역을 지운 것 가운데 나중에 한 쪽을 먼저 되돌린다.
export function drawingUndoFirst(drawing, region, imageId) {
  return Boolean(drawing && drawing.imageId === imageId && !(region && region.imageId === imageId && region.at > drawing.at));
}
