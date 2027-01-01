import assert from "node:assert/strict";
import { loadFrontendModule } from "./frontend_module_loader.mjs";

const {
  normalizedFontSize, normalizedFontWeight, normalizedStrokeWidth,
  normalizeOverlayRegionOverride, normalizeOverlayGuidance,
} = await loadFrontendModule("frontend/src/overlayNormalize.js");

// 글자 크기·굵기·외곽선은 허용 범위로 자르고 반올림한다
assert.equal(normalizedFontSize(3), 8);
assert.equal(normalizedFontSize(500), 400);
assert.equal(normalizedFontSize("abc"), 0);
assert.equal(normalizedFontWeight(430), 450);
assert.equal(normalizedFontWeight(0), 0);
assert.equal(normalizedStrokeWidth(""), 0);
assert.equal(normalizedStrokeWidth("x"), null);
assert.equal(normalizedStrokeWidth(40), 30);

// 영역 수동값: 작은 안전 영역·잘못된 색·허용 밖 정렬은 지우고, 글자 크기를 정하면 크기 증감값은 버린다
assert.deepEqual(normalizeOverlayRegionOverride(null), {});
assert.deepEqual(
  normalizeOverlayRegionOverride({ safe_text_rect: [1.4, 2.6, 5, 40], font_size: 30, font_size_delta: 4, font_color: "red", text_align: "justify", rotation_deg: 80 }),
  { font_size: 30, rotation_deg: 45 },
);
assert.deepEqual(normalizeOverlayRegionOverride({ safe_text_rect: [1.4, 2.6, 40, 40] }).safe_text_rect, [1, 3, 40, 40]);

// 굵기는 etc 글꼴에만 남는다
assert.deepEqual(normalizeOverlayRegionOverride({ font_style: "etc", font_weight: 720 }), { font_style: "etc", font_weight: 700 });
assert.deepEqual(normalizeOverlayRegionOverride({ font_style: "normal", font_weight: 720 }), { font_style: "normal" });

// 부분 스타일은 직접 고친 글이 있을 때만, 글 길이 안에서 남는다
assert.deepEqual(
  normalizeOverlayRegionOverride({ text_override: "가나다", text_spans: [{ start: 1, end: 9, font_color: "#ff0000" }] }).text_spans,
  [{ start: 1, end: 3, font_color: "#ff0000" }],
);
assert.deepEqual(normalizeOverlayRegionOverride({ text_spans: [{ start: 0, end: 1, font_bold: true }] }), {});
assert.deepEqual(normalizeOverlayRegionOverride({ text_override: "가", text_spans: [] }), { text_override: "가" });

// 지우개 사각형은 4px 미만을 버리고 정수로 맞춘다
assert.deepEqual(
  normalizeOverlayGuidance({ eraser_rects: [[0, 0, 2, 9], [1.2, 1.8, 10.4, 10], "bad"], regions: { a: { text_align: "left" } } }),
  { eraser_rects: [[1, 2, 10, 10]], regions: { a: { text_align: "left" } } },
);

console.log("글자 입히기 수동값 정리: 범위 자르기·잘못된 값 제거·etc 굵기·지우개 사각형 통과");

// 박스 크기 조절: 0에 가깝게 줄여도 처음 크기로 튀어 돌아가지 않고 최소 크기(12px)에서 멈춘다.
{
  const { clampEditableRect } = await loadFrontendModule("frontend/src/overlayNormalize.js");
  const img = { width: 1000, height: 1000 };
  const start = [100, 100, 200, 150];
  // 오른쪽 아래 핸들을 왼쪽 위 모서리 근처까지 끌면 왼쪽 위 모서리는 그대로, 크기만 최소
  assert.deepEqual(clampEditableRect([100, 100, 3, 2], img, start, "se"), [100, 100, 12, 12]);
  // 왼쪽 위 핸들을 줄이면 오른쪽 아래 모서리를 고정한다
  assert.deepEqual(clampEditableRect([297, 248, 3, 2], img, start, "nw"), [288, 238, 12, 12]);
  // 오른쪽 변만 끌어 폭만 줄이면 높이는 유지
  assert.deepEqual(clampEditableRect([100, 100, 5, 150], img, start, "e"), [100, 100, 12, 150]);
  // 최소 이상이면 끈 그대로
  assert.deepEqual(clampEditableRect([100, 100, 40, 30], img, start, "se"), [100, 100, 40, 30]);
}

// 박스 삭제 상태: restore_original만 삭제로 본다. 글만 지운 박스(빈 text_override)는 빈칸으로 두는 것이라 다르다
{
  const { isOverlayItemHidden } = await loadFrontendModule("frontend/src/lib.js");
  assert.equal(isOverlayItemHidden({ restore_original: true }), true);
  assert.equal(isOverlayItemHidden({ text_override: "" }), false);
  assert.equal(isOverlayItemHidden({}), false);
  assert.equal(isOverlayItemHidden(null), false);
  // 되살리면 키가 사라지고, 고친 글은 그대로 남는다
  assert.deepEqual(normalizeOverlayRegionOverride({ text_override: "칫", restore_original: undefined }), { text_override: "칫" });
  assert.equal(normalizeOverlayRegionOverride({ restore_original: true }).restore_original, true);

  // 떨림·크기변주 효과 정규화
  assert.deepEqual(
    normalizeOverlayRegionOverride({ text_tremble: 0.45, char_size_jitter: 0.12 }),
    { text_tremble: 0.45, char_size_jitter: 0.12 },
  );
  assert.deepEqual(
    normalizeOverlayRegionOverride({ text_tremble: 5, char_size_jitter: 2 }),
    { text_tremble: 1.5, char_size_jitter: 0.35 },
  );
  assert.deepEqual(
    normalizeOverlayRegionOverride({ text_tremble: 0, char_size_jitter: 0 }),
    {},
  );
  // 굵게(B)·기울임(I) 정규화
  assert.deepEqual(
    normalizeOverlayRegionOverride({ font_bold: true, font_italic: true }),
    { font_bold: true, font_italic: true },
  );
  assert.deepEqual(
    normalizeOverlayRegionOverride({ font_bold: null, font_italic: 0 }),
    {},
  );
  // B를 끈 값은 자동으로 켜진 B를 끄는 데 쓰므로 남기고, 글꼴을 직접 골랐으면 필요 없어 지운다
  assert.deepEqual(normalizeOverlayRegionOverride({ font_bold: false }), { font_bold: false });
  assert.deepEqual(normalizeOverlayRegionOverride({ font_style: "bold", font_bold: false }), { font_style: "bold" });
}
