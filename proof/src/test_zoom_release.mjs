import test from "node:test";
import assert from "node:assert/strict";
import { releasesZoom } from "../../frontend/src/zoomRelease.js";

// 안쪽부터 바깥쪽 순서로 쓴 태그·클래스로 closest/matches만 흉내 낸다.
function el(...chain) {
  const hit = (selector, item) => selector.split(",").map((part) => part.trim()).includes(item);
  return {
    closest: (selector) => {
      const item = chain.find((entry) => hit(selector, entry));
      return item ? { getAttribute: () => item.startsWith("[data-overlay-tool") ? chain.at(-1) : null } : null;
    },
    matches: (selector) => hit(selector, chain[0]),
  };
}

test("오른쪽 패널의 빈 곳과 칸 사이 틈은 선택을 푼다", () => {
  assert.equal(releasesZoom(el("div", ".tools", ".app")), true);
  assert.equal(releasesZoom(el("div", ".overlay-grid", ".workspace", ".app")), true);
  assert.equal(releasesZoom(el(".app")), true);
  assert.equal(releasesZoom(el(".workspace", ".app")), true);
});

test("고른 박스에 쓰는 버튼·입력칸·대화상자와 캔버스 안쪽은 선택을 유지한다", () => {
  for (const control of ["button", "input", "select", "label"]) assert.equal(releasesZoom(el(control, ".tools", ".app")), false);
  assert.equal(releasesZoom(el("div", "[role='dialog']", ".tools", ".app")), false);
  assert.equal(releasesZoom(el("div", ".overlay-canvas-wrap", ".overlay-grid", ".app")), false);
  assert.equal(releasesZoom(el("div", ".backdrop", ".app")), false);
});

test("왼쪽 도구는 화면 이동만 선택을 유지한다", () => {
  assert.equal(releasesZoom(el("[data-overlay-tool]", "eraser")), true);
  assert.equal(releasesZoom(el("[data-overlay-tool]", "hand")), false);
});
