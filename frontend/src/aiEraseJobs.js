// AI 지우개·효과음 다시 그리기 작업 목록의 순수 계산과 문구. 다른 모듈을 import하지 않으며 proof/src/test_ai_erase_jobs.mjs가 검사한다.
// 항목: { key(서버 job_id), sid, id(페이지), name, label, request(서버 요청), status: queued|running|done|failed, viewed, startedAt, tookMs, detail, job }

const STATUS = { queued: "queued", running: "running", done: "done", error: "failed" };

export const isActiveErase = (item) => item.status === "queued" || item.status === "running";

// 카드에 적을 작업 이름. 보낸 요청에서 만든다.
export function requestLabel(request) {
  if (request.mode === "redraw") {
    const texts = (request.areas || []).map((area) => area.korean).filter(Boolean);
    return `${request.target === "final" ? "통번역 이미지" : "효과음"} ${request.areas?.length || 0}곳 다시 그리기${texts.length ? ` "${texts.join("·")}"` : ""}`;
  }
  if (request.region_id != null) return `${[request.region_id, ...(request.extra_region_ids || [])].map((id) => `R${id}`).join("·")} 글자 지우기`;
  if (request.scope === "page") return "쪽 전체 글자 지우기";
  return request.include_sfx ? "대화 영역·효과음 지우기" : "대화 영역 지우기";
}

// 서버가 돌려준 작업 상태를 항목에 반영한다. 걸린 시간은 서버 시각끼리 빼서 이 컴퓨터의 시계와 섞지 않는다.
export function mergeServerJob(item, job, now) {
  const status = STATUS[job.status] || item.status;
  const next = { ...item, status, job };
  if (status === "running" && item.status !== "running") next.startedAt = now;
  if (status === "running") next.detail = job.fallback ? "기본 경로가 실패해 다른 경로로 다시 보내는 중" : "";
  if (status === "done" || status === "failed") next.tookMs = Math.max(0, ((job.finished_at || 0) - (job.started_at || job.created_at || 0)) * 1000);
  if (status === "failed") next.detail = job.error || "실패했습니다";
  return next;
}

export function eraseSummary(items) {
  const count = (status) => items.filter((item) => item.status === status).length;
  return { total: items.length, running: count("running"), done: count("done"), failed: count("failed"), active: items.some(isActiveErase) };
}

export function patchLabel(patch) {
  if (Array.isArray(patch.region_ids) && patch.region_ids.length > 1) return `영역 ${patch.region_ids.map((id) => `R${id}`).join("·")}`;
  if (patch.mode === "redraw") {
    const where = patch.target === "final" ? "통번역 이미지" : patch.scope === "area" || patch.region_id == null ? "효과음" : `영역 R${patch.region_id} 효과음`;
    return `${where}${patch.area_rects?.length > 1 ? ` ${patch.area_rects.length}곳` : ""} 다시 그림${patch.redraw_text ? ` "${patch.redraw_text}"` : ""}`;
  }
  if (patch.region_id != null) return `영역 R${patch.region_id}`;
  if (patch.scope === "regions") return patch.sfx_count > 0 ? `쪽 전체 · 대화 영역 + 효과음 ${patch.sfx_count}개` : "쪽 전체 · 대화 영역만";
  return "쪽 전체 · 모든 글자";
}

function usageText(meta) {
  const sec = meta?.timing?.total_sec;
  const cost = meta?.usage?.estimated_cost_usd;
  return [sec != null ? `${Number(sec).toFixed(0)}초` : null, cost != null ? `약 $${Number(cost).toFixed(3)}` : null].filter(Boolean).join(" · ");
}

// 끝난 작업을 화면에 알릴 때 쓰는 문구. review는 비교 미리보기 위 띠, status는 상태 줄.
export function finishedTexts(job) {
  const meta = job.meta || {};
  const usage = usageText(meta);
  if (meta.target === "final") {
    const note = "감싼 곳만 바꿔 최종 출력에 반영했습니다.";
    return {
      review: { patchId: job.job_id, target: "final", label: patchLabel(meta), usage, note },
      status: `통번역 이미지에서 지정한 곳을 다시 그렸습니다 (${usage}). ${note} 최종 출력에서 확인하고, 아쉬우면 되돌리거나 다시 시도하세요.`,
    };
  }
  const target = meta.mode === "redraw" ? `${meta.scope === "area" ? "지정한 곳의" : `R${meta.region_id}`} 효과음을 한국어로 다시 그려`
    : meta.region_id != null ? `R${meta.region_id} 영역의 AI 지움을` : "AI로 지운 배경을";
  const note = {
    rendered: "마스크와 최종 출력에 바로 반영했습니다.",
    kept_ai_translation: "마스크에 반영했습니다. 최종 출력은 AI 통번역 결과라 그대로 두었습니다.",
    no_final: "마스크에 반영했습니다. 아직 번역 전이라 최종 출력은 번역할 때 함께 만들어집니다.",
    failed: "마스크에는 반영했지만 최종 출력을 다시 그리지 못했습니다. 글자 입히기에서 다시 렌더하세요.",
  }[job.applied?.final_rerender] || "마스크에 반영했습니다.";
  const sfxNote = meta.sfx_error ? ` 효과음 찾기는 실패했습니다(${meta.sfx_error}).` : meta.sfx_count ? ` 효과음 ${meta.sfx_count}개를 찾아 함께 지웠습니다.` : "";
  const redrawNote = meta.mode === "redraw" ? " 그 자리에 번역 글자가 겹쳐 보이면 글자 입히기에서 해당 영역의 글을 비우세요." : "";
  return {
    review: { patchId: job.job_id, label: patchLabel(meta), usage, note },
    status: `${target} 적용했습니다 (${usage}). ${note}${sfxNote}${redrawNote} 비교 미리보기에서 결과를 확인하세요. 부족하면 다시 시도할 수 있습니다.`,
  };
}
