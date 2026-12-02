"""최종 렌더(OCR·번역 실행, 오버레이 적용), 내보내기, 이미지 생성 결과, 작업 파일 제공 라우트.

처리기는 app.py 전역을 app_module.X로 호출 시점에 찾는다. 이유는 routers/__init__.py에 적었다.
"""

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel


class GenerationResultRequest(BaseModel):
    session_id: str
    image_id: str
    result_id: str


class ExportRecoveryRevertRequest(BaseModel):
    session_id: str
    image_id: str
    font_path: str | None = None
    tracking_offset: int | None = None


def write_generated_final(preview_path: str, final_path: str, original_size: list[int] | None) -> None:
    """생성 후보 PNG를 최종 출력 JPEG로 쓴다. 다른 페이지와 크기를 맞추도록 원본 크기로 맞춘다."""
    import os
    import tempfile

    from PIL import Image

    target = Path(final_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(preview_path) as image:
        image = image.convert("RGB")
        if original_size and list(image.size) != list(original_size):
            image = image.resize(tuple(int(v) for v in original_size), Image.LANCZOS)
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".jpg", delete=False) as stream:
            temporary = Path(stream.name)
        try:
            image.save(temporary, format="JPEG", quality=92)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def build_router(app_module) -> APIRouter:
    router = APIRouter()

    @router.get("/api/image-generation/{session_id}/{image_id}")
    def read_image_generation(session_id: str, image_id: str) -> dict:
        try:
            return _generation_status_with_urls(_generation_store().status(session_id, image_id))
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _generation_store():
        return app_module.ImageGenerationStore(app_module.ROOT)

    def _generation_status_with_urls(result: dict) -> dict:
        for item in result["results"]:
            item["preview_url"] = app_module.file_url(item["preview_path"])
        return result

    def _page_record_for(session_id: str, image_id: str) -> dict[str, Any]:
        source = app_module.get_image(session_id, image_id)
        return app_module.image_record(session_id, Path(source["input_path"]), source.get("image_sha256"), source, probe_image=False, include_detail=False)

    @router.post("/api/image-generation/discard")
    def discard_image_generation(req: GenerationResultRequest) -> dict:
        """생성 후보를 버림 표시한다. 파일은 지우지 않는다."""
        # 지금 최종 출력으로 쓰이는 후보를 버리면 출력과 후보 목록이 어긋난다. 먼저 되돌리게 한다.
        record = _page_record_for(req.session_id, req.image_id)
        recovery = app_module.load_json(record["export_recovery_json"], default={})
        if isinstance(recovery, dict) and recovery.get("status") == "generated" and recovery.get("result_id") == req.result_id:
            raise HTTPException(status_code=409, detail="최종 출력에 적용 중인 후보입니다. '되돌리기'를 먼저 하세요.")
        try:
            return _generation_status_with_urls(_generation_store().discard(req.session_id, req.image_id, req.result_id))
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/image-generation/apply")
    def apply_image_generation(req: GenerationResultRequest) -> dict[str, Any]:
        """생성 후보를 최종 출력으로 적용한다. AI 통번역(export_recovery)과 같은 표시를 남기고, 바뀌기 전 최종 출력은 보존한다."""
        if app_module.page_processing_excluded(req.session_id, req.image_id):
            raise HTTPException(status_code=409, detail="처리 제외 페이지입니다. 처리 대상으로 복원한 뒤 적용하세요.")
        store = _generation_store()
        try:
            item = store.result(req.session_id, req.image_id, req.result_id)
            if item.get("status") == "discarded":
                raise ValueError("버린 생성 결과는 적용할 수 없습니다")
            record = _page_record_for(req.session_id, req.image_id)
            store.preserve_final(req.session_id, req.image_id, record["final_jpg"], "replaced")
            write_generated_final(item["preview_path"], record["final_jpg"], item.get("original_size"))
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        existing = app_module.load_json(record["export_recovery_json"], default={})
        try:
            attempts = int(existing.get("attempts", 0)) + 1 if isinstance(existing, dict) else 1
        except (TypeError, ValueError):
            attempts = 1
        app_module.write_json(record["export_recovery_json"], {
            "status": "generated",
            "source": "image_generation_result",
            "generated_at": item.get("created_at"),
            "applied_at": app_module.dt.datetime.now(app_module.dt.timezone.utc).isoformat(),
            "attempts": attempts,
            "model": item.get("actual_model") or item.get("execution") or "codex_builtin_imagegen",
            "result_id": req.result_id,
            "final_path": record["final_jpg"],
        })
        store.mark_applied(req.session_id, req.image_id, req.result_id)
        return {
            "ok": True,
            "image": app_module.page_record(req.session_id, req.image_id),
            "generation": _generation_status_with_urls(store.status(req.session_id, req.image_id)),
        }

    @router.post("/api/export-recovery/revert")
    def revert_export_recovery(req: ExportRecoveryRevertRequest) -> dict[str, Any]:
        """AI 통번역으로 바꾼 최종 출력을 글자 입히기 결과로 되돌린다.

        지금 최종 출력(AI 결과)은 생성 후보 폴더에 보존한다. 번역·마스크가 있으면 글자 입히기를 다시 렌더하고,
        없으면 최종 출력을 비워 AI 적용 전 상태로 돌린다.
        """
        record = _page_record_for(req.session_id, req.image_id)
        recovery = app_module.load_json(record["export_recovery_json"], default={})
        if not isinstance(recovery, dict) or recovery.get("status") != "generated":
            raise HTTPException(status_code=409, detail="AI 통번역이 적용된 페이지가 아닙니다.")
        try:
            _generation_store().preserve_final(req.session_id, req.image_id, record["final_jpg"], "reverted")
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=f"AI 결과를 보존하지 못해 되돌리지 않았습니다: {exc}") from exc
        rendered = False
        if Path(record["integrated_json"]).exists() and Path(record["masked_jpg"]).exists():
            try:
                # 렌더가 끝나면 export_recovery 표시도 함께 지워진다.
                app_module.render_overlay_for_record(record, req.font_path, req.tracking_offset)
                rendered = True
            except HTTPException:
                rendered = False
        if not rendered:
            Path(record["final_jpg"]).unlink(missing_ok=True)
            app_module.clear_export_recovery_metadata(record)
        return {"ok": True, "rendered": rendered, "image": app_module.page_record(req.session_id, req.image_id)}

    @router.post("/api/run-final")
    def run_final(req: app_module.RunFinalRequest) -> dict[str, Any]:
        if app_module.page_processing_excluded(req.session_id, req.image_id):
            return {"ok": True, "image": app_module.page_record(req.session_id, req.image_id)}
        try:
            context = app_module.session_glossary_snapshot(req.session_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        source = app_module.get_image(req.session_id, req.image_id)
        try:
            refreshed = app_module.run_final_for_item(
                req.session_id,
                source,
                req.extra_prompt,
                req.font_path,
                req.tracking_offset,
                req.overlay_guidance,
                req.force,
                ocr_model=req.ocr_model,
                replace_overlay=req.replace,
                glossary_context=context,
            )
        except Exception as exc:
            record = app_module.image_record(req.session_id, Path(source["input_path"]), source.get("image_sha256"))
            app_module.mark_ocr_status(record, "failed", "실패", str(exc))
            raise
        return {"ok": True, "image": refreshed}

    @router.post("/api/run-final-stream")
    def run_final_stream(req: app_module.RunFinalRequest) -> StreamingResponse:
        return StreamingResponse(app_module.stream_run_final(req), media_type="application/x-ndjson")

    @router.post("/api/overlay/apply")
    def apply_overlay(req: app_module.OverlayRequest) -> dict[str, Any]:
        if app_module.page_processing_excluded(req.session_id, req.image_id):
            raise HTTPException(status_code=409, detail="처리 제외 페이지입니다. 처리 대상으로 복원한 뒤 편집하세요.")
        source = app_module.get_image(req.session_id, req.image_id)
        # 렌더에는 경로만 필요하다. 원본 전체를 여는 여백 probe는 하지 않고 manifest 크기 정보를 쓴다.
        record = app_module.image_record(req.session_id, Path(source["input_path"]), source.get("image_sha256"), source, probe_image=False, include_detail=False)
        app_module.store_overlay_guidance(record, req.overlay_guidance, req.replace)
        app_module.render_overlay_for_record(record, req.font_path, req.tracking_offset)
        return {"ok": True, "image": app_module.page_record(req.session_id, req.image_id)}

    @router.get("/api/session/{session_id}/export")
    def export_session(session_id: str) -> FileResponse:
        zip_path = app_module.build_session_export_zip(session_id)
        return FileResponse(zip_path, media_type="application/zip", filename=zip_path.name)

    @router.get("/api/session/{session_id}/export-psd")
    def export_session_psd(session_id: str) -> FileResponse:
        zip_path = app_module.build_session_psd_export_zip(session_id)
        return FileResponse(zip_path, media_type="application/zip", filename=zip_path.name)

    @router.get("/api/session/{session_id}/page/{image_id}/psd")
    def export_page_psd(session_id: str, image_id: str) -> FileResponse:
        psd_path = app_module.build_page_psd_file(session_id, image_id)
        return FileResponse(psd_path, media_type="image/vnd.adobe.photoshop", filename=psd_path.name)

    @router.post("/api/export/generate-missing")
    def generate_missing_final_images(req: app_module.GenerateMissingFinalRequest) -> dict[str, Any]:
        return app_module.generate_missing_finals_with_openai(req)

    @router.post("/api/export/generate-missing/stream")
    def generate_missing_final_images_stream(req: app_module.GenerateMissingFinalRequest) -> StreamingResponse:
        return StreamingResponse(app_module.stream_generate_missing_finals(req), media_type="application/x-ndjson")

    @router.get("/api/file")
    def get_file(path: str) -> FileResponse:
        # 세션·캐시 폴더 아래의 이미지만 내려준다. 저장소 루트 전체를 열면 .env나 인증서 파일까지 읽힌다.
        resolved = Path(path).resolve()
        servable_roots = (app_module.SESSION_ROOT, app_module.INPUT_CACHE_DIR, app_module.ANALYSIS_CACHE_DIR)
        if resolved.suffix.lower() not in app_module.IMAGE_EXTS or not (any(
            resolved.is_relative_to(root.resolve()) for root in servable_roots
        ) or app_module.source_library().allowed_source(resolved, app_module.SESSION_ROOT)):
            raise HTTPException(status_code=403, detail="File outside workspace is not served")
        if not resolved.exists():
            raise HTTPException(status_code=404, detail="File not found")
        return FileResponse(resolved)

    return router
