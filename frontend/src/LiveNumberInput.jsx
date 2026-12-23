import { useEffect, useRef, useState } from "react";

// 글자 입히기의 숫자 칸(글자 크기·외곽선 두께). 칸을 벗어나지 않아도 유효한 값이 되면 바로 반영해,
// 자동 미리보기(편집 후 0.3초)가 곧바로 다시 그리게 한다.
// 입력 중에는 칸을 다시 만들지 않아 커서가 튀지 않고, 칸 밖의 값 변화(±버튼·실행 취소)는 입력 중이 아닐 때 따라간다.
export default function LiveNumberInput({ min, max, value, onCommit, ...rest }) {
  const shown = value == null || value === "" ? "" : String(value);
  const [draft, setDraft] = useState(shown);
  const focusedRef = useRef(false);
  // 직접 입력한 적이 없으면 칸을 벗어날 때 저장하지 않는다(눌러 보기만 해도 자동값이 고정되던 문제).
  const typedRef = useRef(false);
  useEffect(() => { if (!focusedRef.current) setDraft(shown); }, [shown]);
  const parse = (text) => {
    const number = Math.round(Number(text));
    return text !== "" && Number.isFinite(number) && number >= min && number <= max ? number : null;
  };
  const differs = (number) => String(number) !== shown;
  return (
    <input
      {...rest}
      type="number"
      min={min}
      max={max}
      value={draft}
      onFocus={() => { focusedRef.current = true; typedRef.current = false; }}
      onChange={(event) => {
        typedRef.current = true;
        setDraft(event.target.value);
        const number = parse(event.target.value);
        if (number != null && differs(number)) onCommit(number);
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter") event.currentTarget.blur();
        // 자연수만 받는다. 부호·소수점이 들어가면 값이 비거나 엉뚱하게 바뀐다.
        if (["+", "-", "e", "E", "."].includes(event.key)) event.preventDefault();
        event.stopPropagation();
      }}
      onBlur={() => {
        focusedRef.current = false;
        const number = typedRef.current ? parse(draft) : null;
        if (number != null && differs(number)) onCommit(number);
        setDraft(number != null ? String(number) : shown);
      }}
    />
  );
}
