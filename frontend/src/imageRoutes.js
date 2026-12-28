// 프로젝트 설정의 이미지 AI 경로. 목록과 기본값은 서버 pipeline/image_routes.py가 /api/ocr-models로 알려 준다.
export const IMAGE_JOBS = ["translate", "erase", "redraw"];

// 고른 경로가 없으면(빈 값) 작업의 기본 경로를 쓴다.
export function effectiveRoute(catalog, routes, job) {
  const spec = catalog?.jobs?.[job];
  if (!spec) return "";
  return spec.routes.includes(routes?.[job]) ? routes[job] : spec.default;
}

export function routeInfo(catalog, routes, job) {
  return catalog?.routes?.[effectiveRoute(catalog, routes, job)] || null;
}

export function routeWarning(catalog, routes, job) {
  return catalog?.jobs?.[job]?.warnings?.[effectiveRoute(catalog, routes, job)] || "";
}

export function routeOptions(catalog, job) {
  const spec = catalog?.jobs?.[job];
  if (!spec) return [];
  return spec.routes.map((id) => {
    const route = catalog.routes[id];
    const marks = [spec.recommended.includes(id) ? "추천" : "", route.ready ? "" : id === "codex" ? "로그인 필요" : "키 없음"].filter(Boolean);
    return { id, label: `${route.label}${marks.length ? ` (${marks.join(", ")})` : ""}` };
  });
}
