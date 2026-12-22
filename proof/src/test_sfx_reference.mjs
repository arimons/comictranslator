import assert from "node:assert/strict";
import test from "node:test";
import { matchScore, normalizeReading } from "../../frontend/src/sfxReference.js";

test("효과음 읽기는 서버와 같은 규칙으로 맞춘다", () => {
  assert.equal(normalizeReading("ギィーン！"), "ギイン");
  assert.equal(normalizeReading("どきっ"), "ドキ");
});

test("원문과 같은 읽기가 가장 높고, 앞 글자만 읽힌 원문도 맞춘다", () => {
  assert.equal(matchScore("ギン", "ギン！"), 2);
  assert.equal(matchScore("ギン", "ギ"), 1);
  assert.equal(matchScore("ドン", "ドンッ…ドン"), 1);
  assert.equal(matchScore("キン", "ドン"), 0);
  assert.equal(matchScore("キン", ""), 0);
});
