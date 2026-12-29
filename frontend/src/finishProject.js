import { askConfirm, showNotice } from "./dialogs.js";
import { api } from "./lib.js";

export function sizeLabel(bytes) {
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)}GB` : bytes >= 1e6 ? `${Math.round(bytes / 1e6)}MB` : `${Math.max(1, Math.round(bytes / 1e3))}KB`;
}

// "작업 완료": 줄어들 용량을 먼저 보여 주고, 확인하면 비교·요청 이미지와 미리보기를 지운다. 내보내기와는 별개다.
// 지웠으면 결과({ files, bytes }), 취소했거나 지울 것이 없으면 null.
export async function finishProject(sessionId, label) {
  const path = `/api/session/${encodeURIComponent(sessionId)}/finish`;
  const plan = await api(path);
  if (!plan.files) {
    await showNotice({ title: "작업 완료", message: `${label}에는 지울 중간 이미지가 없습니다.` });
    return null;
  }
  const go = await askConfirm({
    title: "작업 완료",
    message: `${label}에서 ${sizeLabel(plan.bytes)}를 비웁니다. AI 작업의 비교·요청 이미지와 복원 미리보기 ${plan.files}개를 지웁니다. AI 결과 조각, 편집 내용, 마스크, 완성본, 입력 이미지는 그대로 남아서 다시 열어 편집할 수 있습니다. 미리보기는 쪽을 열 때 다시 만들어집니다.`,
    confirmLabel: `${sizeLabel(plan.bytes)} 비우기`,
  });
  return go ? api(path, { method: "POST" }) : null;
}
