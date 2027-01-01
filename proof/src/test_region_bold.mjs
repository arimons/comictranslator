import test from "node:test";
import assert from "node:assert/strict";
import { boldPatch, regionBoldOn } from "../../frontend/src/lib.js";
import { normalizeOverlayRegionOverride } from "../../frontend/src/overlayNormalize.js";

test("자동 Medium 박스는 B가 켜진 것으로 보이고, 끈 값은 저장된다", () => {
  assert.equal(regionBoldOn({}, true), true);
  const off = normalizeOverlayRegionOverride(boldPatch({}, true, false));
  assert.equal(off.font_bold, false);
  assert.equal(regionBoldOn(off, true), false);
  const on = normalizeOverlayRegionOverride({ ...off, ...boldPatch(off, true, true) });
  assert.equal("font_bold" in on, false);
  assert.equal(regionBoldOn(on, true), true);
});

test("보통 박스와 글꼴을 직접 고른 박스는 B를 눌러야 켜진다", () => {
  assert.equal(regionBoldOn({}, false), false);
  assert.equal(regionBoldOn({ font_style: "bold" }, true), false);
  assert.equal(boldPatch({}, false, true).font_bold, true);
  assert.equal(boldPatch({ font_bold: true }, false, false).font_bold, null);
});
