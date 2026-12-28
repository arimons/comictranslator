import { useState } from "react";
import { api } from "./lib.js";
import { IMAGE_JOBS, effectiveRoute, routeInfo, routeOptions, routeWarning } from "./imageRoutes.js";

// 프로젝트 설정: 통번역·AI 지우개·효과음 다시 그리기를 각각 어느 창구로 보낼지 고른다.
// 홈의 작업 옵션과 편집기의 번역·작업 드로어가 함께 쓴다.
export default function ImageRouteSettings({ catalog, routes, onChange, disabled = false }) {
  const [checks, setChecks] = useState({});
  if (!catalog?.jobs) return null;

  async function check(route) {
    setChecks((current) => ({ ...current, [route]: { loading: true } }));
    let result;
    try {
      result = await api("/api/image-routes/check", { method: "POST", body: JSON.stringify({ route }) });
    } catch (err) {
      result = { ok: false, message: String(err.message || err) };
    }
    setChecks((current) => ({ ...current, [route]: result }));
  }

  return (
    <div className="image-routes">
      {IMAGE_JOBS.map((job) => {
        const spec = catalog.jobs[job];
        const route = effectiveRoute(catalog, routes, job);
        const info = routeInfo(catalog, routes, job);
        const warning = routeWarning(catalog, routes, job);
        const checked = checks[route];
        return (
          <div className="image-route" key={job}>
            <label htmlFor={`image-route-${job}`}>{spec.label}</label>
            <div className="image-route-pick">
              <select id={`image-route-${job}`} value={spec.routes.includes(routes?.[job]) ? routes[job] : ""} disabled={disabled} onChange={(event) => onChange(job, event.target.value)}>
                <option value="">기본값 · {catalog.routes[spec.default].label}</option>
                {routeOptions(catalog, job).map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
              <button type="button" onClick={() => check(route)} disabled={checked?.loading} title="이미지를 만들지 않고 이 경로가 응답하는지 확인합니다">{checked?.loading ? "확인 중…" : "연결 확인"}</button>
            </div>
            <small>{info.billing}. {spec.note}</small>
            {warning ? <small className="image-route-warn">{warning}</small> : null}
            {checked && !checked.loading ? <small role="status" className={checked.ok ? "image-route-ok" : "image-route-fail"}>{checked.message}</small> : null}
          </div>
        );
      })}
    </div>
  );
}
