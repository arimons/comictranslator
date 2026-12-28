export const ROUTE_NAMES = { openai: "OpenAI", gemini: "Gemini API", vertex: "Vertex" };

// 글자인식·번역 모델 선택 상자. 번역·작업 드로어와 프로젝트 AI 설정 창이 함께 쓴다.
export default function OcrModelSelect({ id, models, value, keyReady, disabled, onChange }) {
  return (
    <select id={id} value={value} onChange={(event) => onChange(event.target.value)} disabled={disabled || !models.length}
      title={models.find((model) => model.id === value)?.note || undefined}>
      {["openai", "gemini", "vertex"].map((provider) => {
        const group = models.filter((model) => model.provider === provider);
        return group.length ? (
          <optgroup key={provider} label={`${ROUTE_NAMES[provider]}${keyReady[provider] === false ? " · 키 없음" : ""}`}>
            {group.map((model) => <option key={model.id} value={model.id} title={model.note || undefined}>{model.label || model.id}</option>)}
          </optgroup>
        ) : null;
      })}
    </select>
  );
}
