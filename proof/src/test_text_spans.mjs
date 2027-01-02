import assert from "node:assert/strict";
import { loadFrontendModule } from "./frontend_module_loader.mjs";

const { applySpanStyle, layoutRichText, lineRangeAt, normalizeSpans, selectionRects, shiftSpans, wordRangeAt } = await loadFrontendModule("frontend/src/textSpans.js");
const RED = "#ff0000";
const red = (start, end) => ({ start, end, font_color: RED });

// 구간 정리: 붙은 같은 스타일은 합치고, 잘못된 값과 글 밖 구간은 버린다
assert.deepEqual(normalizeSpans([red(0, 2), red(2, 4), { start: 5, end: 6 }, red(9, 12)], 8), [red(0, 4)]);
assert.deepEqual(normalizeSpans([{ start: 0, end: 2, font_color: "red", font_scale: 1, font_style: "etc" }], 4), []);

// 일부에만 얹기·겹치기·되돌리기
let spans = applySpanStyle([], 6, 1, 4, { font_color: RED });
assert.deepEqual(spans, [red(1, 4)]);
spans = applySpanStyle(spans, 6, 3, 5, { font_scale: 1.5 });
assert.deepEqual(spans, [red(1, 3), { start: 3, end: 4, font_scale: 1.5, font_color: RED }, { start: 4, end: 5, font_scale: 1.5 }]);
assert.deepEqual(applySpanStyle(spans, 6, 0, 6, { font_color: null, font_scale: null }), []);

// 글을 고쳐도 스타일은 원래 글자를 따라간다
assert.deepEqual(shiftSpans([red(3, 5)], "가나 다라", "아 가나 다라", 2), [red(5, 7)]);
assert.deepEqual(shiftSpans([red(3, 5)], "가나 다라", "나 다라", 0), [red(2, 4)]);
assert.deepEqual(shiftSpans([red(0, 2)], "가나다", "가나마다", 3), [red(0, 3)], "끝에 이어 쓰면 앞 글자를 잇는다");
assert.deepEqual(shiftSpans([red(1, 2)], "가나다", "가낙다", 2), [red(1, 2)], "한글 조합 중 바뀌는 글자도 스타일을 지킨다");
assert.deepEqual(shiftSpans([red(1, 2)], "아아아", "아아아아", 1), [red(2, 3)], "같은 글자가 이어져도 커서로 넣은 자리를 가린다");
assert.deepEqual(shiftSpans([red(0, 3)], "가나다", "", 0), []);
assert.deepEqual(shiftSpans([red(2, 3)], "가\n나", "가\n다나", 3), [red(2, 4)], "줄 맨 앞은 뒤 글자를 잇는다");

// 배치: 글자 하나가 10×배율인 가짜 글꼴
const measure = (css, tracking, text) => {
  const size = Number(css);
  return { width: text.length * (size + tracking), inkTop: size * 0.8, inkBottom: 0, ascent: size * 0.8, descent: size * 0.2 };
};
const fontFor = (style) => ({ css: String(10 * (style.font_scale || 1)), sizeRatio: style.font_scale || 1, tracking: 0 });
const common = { lineHeight: 12, align: "center", anchors: { left: 40, center: 100, right: 160 }, centerY: 50, fontFor, measure };
const plain = layoutRichText({ ...common, text: "가나\n다라", spans: [] });
assert.equal(plain.lines[1].baseline - plain.lines[0].baseline, 12);
const rich = layoutRichText({ ...common, text: "가나\n다라", spans: [{ start: 1, end: 2, font_scale: 2 }] });
assert.equal(rich.lines[0].x, 85);
assert.equal(rich.lines[0].width, 30);
assert.ok(Math.abs(rich.lines[1].baseline - rich.lines[0].baseline - 12 * (0.8 + 0.4)) < 1e-9);
assert.ok(Math.abs((rich.lines[0].baseline - 16 + rich.lines[1].baseline) / 2 - 50) < 1e-9, "잉크 가운데가 centerY");
assert.equal(rich.caretAt(1).height, 10);
assert.equal(rich.caretAt(2).height, 20);
assert.equal(rich.caretAt(2).left, 115);
assert.equal(rich.offsetAt(96, rich.lines[0].baseline), 1);
assert.equal(rich.offsetAt(500, 500), 5);
assert.equal(rich.offsetAt(0, -500), 0);
assert.equal(rich.offsetVertical(2, 1), 5);
assert.equal(rich.offsetVertical(2, -1), null);
const rects = selectionRects("가나\n다라", 0, 4, rich.caretAt);
assert.equal(rects.length, 2);
assert.deepEqual([rects[0].left, rects[0].width, rects[0].height], [85, 30, 20]);
// 빈 글과 빈 줄에도 커서가 있다
// 정렬은 고른 글자가 있는 줄 전체에 적용하고, 나머지 줄은 박스 정렬을 따른다.
assert.deepEqual(lineRangeAt("가나\n\n다라\n마", 1, 2), [0, 2]);
assert.deepEqual(lineRangeAt("가나\n\n다라\n마", 0, 3), [0, 2]);
assert.deepEqual(lineRangeAt("가나\n\n다라\n마", 5, 8), [4, 8]);
const aligned = layoutRichText({ ...common, text: "가나\n\n다라", spans: applySpanStyle([], 6, 0, 2, { text_align: "right" }) });
assert.equal(aligned.lines[0].x + aligned.lines[0].width, 160);
assert.equal(aligned.lines[2].x + aligned.lines[2].width / 2, 100);
assert.equal(layoutRichText({ ...common, text: "", spans: [] }).caretAt(0).left, 100);
assert.equal(layoutRichText({ ...common, text: "가\n\n나", spans: [red(0, 1)] }).caretAt(2).left, 100);

assert.deepEqual(wordRangeAt("가나 다라마 바", 4), [3, 6]);

console.log("부분 스타일: 구간 정리·적용·글 수정 추적·배치·커서·선택 통과");
