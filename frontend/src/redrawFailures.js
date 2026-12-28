// "전체 다시 그리기" 진행 이벤트에서 실패한 쪽을 모아 사람이 찾을 수 있는 문장으로 바꾼다.

export function collectRedrawFailure(failures, event) {
  const status = String(event?.status || "");
  if (event?.type === "progress" && status.startsWith("failed")) {
    failures.push({ id: event.image_id, reason: status.replace(/^failed:\s*/, "") || "이유를 받지 못했습니다" });
  }
}

// images가 있으면 화면의 쪽 번호를 함께 적는다(홈에서는 목록이 없어 이름만).
export function redrawFailureLines(failures, images = []) {
  return failures.map(({ id, reason }) => {
    const index = images.findIndex((image) => image.id === id);
    return `${index >= 0 ? `${index + 1}쪽 ` : ""}${id}: ${reason}`;
  });
}
