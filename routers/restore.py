"""배경 복원·AI 글자 지우기 라우트(/api/restore/*).

처리기는 app.py 전역을 app_module.X로 호출 시점에 찾는다. 이유는 routers/__init__.py에 적었다.
"""

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse


def build_router(app_module) -> APIRouter:
    router = APIRouter()

    @router.get("/api/restore/status")
    def restore_status() -> dict[str, Any]:
        from pipeline.background_restore import ENGINES, RESOLUTION_CHOICES

        return {
            "engines": list(ENGINES),
            "resolutions": list(RESOLUTION_CHOICES),
        }

    @router.get("/api/restore/info")
    def restore_info_endpoint(session_id: str, image_id: str) -> dict[str, Any]:
        return app_module.restore_info(app_module._restore_record(session_id, image_id))

    @router.get("/api/restore/preview")
    def restore_preview(session_id: str, image_id: str) -> FileResponse:
        """'작업 완료'로 지운 미리보기를 다시 만들어 보여 준다. 파일이 있으면 화면은 /api/file 주소를 쓴다."""
        preview = app_module.ensure_restore_preview(app_module._restore_record(session_id, image_id))
        if preview is None:
            raise HTTPException(status_code=404, detail="적용한 복원 결과가 없습니다")
        return FileResponse(preview)

    @router.post("/api/restore/auto-mask")
    def restore_auto_mask(req: app_module.RestoreAutoMaskRequest) -> dict[str, Any]:
        return app_module.build_restore_auto_mask(req)

    @router.post("/api/restore/mask")
    def restore_save_mask(req: app_module.RestoreMaskRequest) -> dict[str, Any]:
        import cv2

        from pipeline.background_restore import decode_mask_png

        record = app_module._restore_record(req.session_id, req.image_id)
        original = app_module._read_bgr(record["input_path"])
        mask = decode_mask_png(req.mask_png, original.shape[1], original.shape[0])
        Path(record["restore_dir"]).mkdir(parents=True, exist_ok=True)
        cv2.imwrite(record["restore_mask_png"], mask)
        return app_module.restore_info(app_module._restore_record(req.session_id, req.image_id))

    @router.post("/api/restore/ai-erase")
    def restore_ai_erase(req: app_module.AiEraseRequest) -> dict[str, Any]:
        return app_module.submit_ai_erase_job(req)

    @router.post("/api/restore/ai-erase/estimate")
    def restore_ai_erase_estimate(req: app_module.AiEraseRequest) -> dict[str, Any]:
        return app_module.estimate_ai_erase_cost(req)

    @router.get("/api/sfx/presets")
    def sfx_presets() -> dict[str, Any]:
        # 오른쪽 패널의 효과음 대응표(참조용). 자동으로 번역에 넣지 않는다.
        from pipeline.sfx_suggest import PRESETS

        return {"entries": [{"reading": reading, "items": [{"text": ko, "note": note} for ko, note in items]} for reading, items in PRESETS.items()]}

    @router.post("/api/restore/ai-erase/sfx-suggest")
    def restore_ai_erase_sfx_suggest(req: app_module.SfxSuggestRequest) -> dict[str, Any]:
        return app_module.suggest_sfx_for_region(req)

    @router.post("/api/restore/run")
    def restore_run(req: app_module.RestoreRunRequest) -> dict[str, Any]:
        return app_module.submit_restore_job(req)

    @router.get("/api/restore/job/{job_id}")
    def restore_job(job_id: str) -> dict[str, Any]:
        with app_module._RESTORE_JOBS_LOCK:
            job = app_module._RESTORE_JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="복원 작업을 찾을 수 없습니다")
        return app_module._restore_job_public(job)

    @router.post("/api/restore/accept")
    def restore_accept(req: app_module.RestoreAcceptRequest) -> dict[str, Any]:
        return app_module.accept_restore_job(req)

    @router.post("/api/restore/dot-fill")
    def restore_dot_fill(req: app_module.RestoreDotFillRequest) -> dict[str, Any]:
        return app_module.apply_dot_fill_patch(req)

    @router.post("/api/restore/patch/remove")
    def restore_patch_remove(req: app_module.RestorePatchRemoveRequest) -> dict[str, Any]:
        return app_module.remove_restore_patch(req)

    @router.post("/api/restore/patch/undo-remove")
    def restore_patch_undo_remove(req: app_module.RestorePatchRemoveRequest) -> dict[str, Any]:
        return app_module.undo_remove_restore_patch(req)

    return router
