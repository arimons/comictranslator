// 효과음 대응표(SfxReferencePanel)의 읽기 맞추기. 화면 없이 테스트하려고 분리했다.
// 서버(pipeline/sfx_suggest.py normalize_reading)와 같은 규칙: 히라가나→가타카나, 작은 모음→큰 글자, 촉음·장음·부호 제거
const STRIP = /[ッっーｰ〜~！!？?・･…\s\u3000「」『』。、.,]/g;
const SMALL = { "ァ": "ア", "ィ": "イ", "ゥ": "ウ", "ェ": "エ", "ォ": "オ", "ャ": "ヤ", "ュ": "ユ", "ョ": "ヨ", "ヮ": "ワ" };

export function normalizeReading(value) {
  const katakana = Array.from(String(value || "")).map((ch) => (ch >= "ぁ" && ch <= "ゖ" ? String.fromCharCode(ch.charCodeAt(0) + 0x60) : ch)).join("");
  return katakana.replace(STRIP, "").replace(/[ァィゥェォャュョヮ]/g, (ch) => SMALL[ch]);
}

// 원문과 맞는 정도: 2=읽기가 같음, 1=원문이 읽기의 앞부분(OCR이 앞 글자만 읽은 경우)이거나 원문 안에 읽기가 들어 있음
export function matchScore(reading, query) {
  const key = normalizeReading(query);
  if (!key) return 0;
  if (reading === key) return 2;
  if (reading.startsWith(key) || (reading.length >= 2 && key.includes(reading))) return 1;
  return 0;
}
