"""최종 렌더(OCR·번역 실행, 오버레이 적용), 내보내기, 이미지 생성 결과, 작업 파일 제공 라우트.

처리기는 app.py 전역을 app_module.X로 호출 시점에 찾는다. 이유는 routers/__init__.py에 적었다.
"""

import base64
import threading
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from pipeline.image_store import find_image


class GenerationResultRequest(BaseModel):
    session_id: str
    image_id: str
    result_id: str


class ExportPrepareRequest(BaseModel):
    kind: Literal["images", "psd", "page_psd"] = "images"
    image_id: str = ""


class FontCandidateRequest(BaseModel):
    session_id: str
    image_id: str
    text: str = Field(min_length=1, max_length=2000)
    font_size: int = Field(ge=8, le=400)
    inner_rect: list[int] = Field(min_length=4, max_length=4)
    override: dict[str, Any] = {}
    eraser_rects: list[list[float]] = []
    stroke_width: int = Field(default=0, ge=0, le=30)
    vertical: bool = False
    # 이미 보여 준 글꼴과 자주 고른 글꼴(파일 이름)
    exclude: list[str] = []
    favorites: list[str] = []
    count: int = Field(default=15, ge=1, le=24)
    shuffle: bool = False


class LiveTextRequest(BaseModel):
    session_id: str
    image_id: str
    # 그릴 박스의 수동값 키(예 "tg:3", "free:1")와 고치는 중인 글을 넣은 전체 수동값
    key: str
    overlay_guidance: dict[str, Any]
    font_path: str | None = None
    text: str = Field(default="", max_length=4000)
    vertical: bool = False


class CancelRunRequest(BaseModel):
    session_id: str


class ExportRecoveryRevertRequest(BaseModel):
    session_id: str
    image_id: str
    font_path: str | None = None
    tracking_offset: int | None = None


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
            store.apply_result(req.session_id, req.image_id, req.result_id)
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "ok": True,
            "image": app_module.page_record(req.session_id, req.image_id),
            "generation": _generation_status_with_urls(store.status(req.session_id, req.image_id)),
        }

    @router.post("/api/export-recovery/rebase")
    def rebase_on_translated_final(req: ExportRecoveryRevertRequest) -> dict[str, Any]:
        """AI 통번역 이미지를 새 바탕으로 놓아 다시 분석·편집할 수 있게 한다. 이어서 분석과 번역을 돌려야 글자가 다시 입혀진다."""
        return app_module.rebase_page_on_translated_final(req.session_id, req.image_id)

    @router.post("/api/export-recovery/rebase/undo")
    def undo_rebase(req: ExportRecoveryRevertRequest) -> dict[str, Any]:
        """바탕으로 삼기 전의 통번역 결과로 되돌린다."""
        return app_module.undo_page_rebase(req.session_id, req.image_id)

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
        if not app_module.RUNNING_PAGES.claim(req.session_id, req.image_id, "ocr", "running"):
            raise HTTPException(status_code=409, detail="이 페이지는 이미 번역하거나 이미지를 만드는 중입니다. 끝난 뒤 다시 시도하세요.")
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
        finally:
            app_module.RUNNING_PAGES.release(req.session_id, req.image_id)
        return {"ok": True, "image": refreshed}

    @router.post("/api/run-final-stream")
    def run_final_stream(req: app_module.RunFinalRequest) -> StreamingResponse:
        return StreamingResponse(app_module.stream_run_final(req), media_type="application/x-ndjson")

    @router.get("/api/session/{session_id}/running")
    def running_pages(session_id: str) -> dict[str, Any]:
        """서버가 지금 처리 중인 페이지. 새로고침한 화면이 진행 상태를 다시 알아낼 때 쓴다."""
        return {"pages": app_module.RUNNING_PAGES.active(session_id), "restore_jobs": app_module.active_restore_jobs(session_id),
                "hydrating": app_module.load_hydration_pending(session_id)}

    @router.post("/api/run-final/cancel")
    def cancel_run_final(req: CancelRunRequest) -> dict[str, Any]:
        """아직 시작하지 않은 번역만 멈춘다. 이미 모델을 부른 페이지는 끝까지 처리한다."""
        return {"ok": True, "cancelled_batches": app_module.RUNNING_PAGES.cancel(req.session_id)}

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

    @router.post("/api/overlay/font-candidates")
    def font_candidates(req: FontCandidateRequest) -> dict[str, Any]:
        """고른 박스의 대사를 여러 글꼴로 그린 비교 그림을 돌려준다. 파일을 저장하지 않고 AI도 부르지 않는다."""
        from pipeline.font_candidates import candidate_pool, pick_candidates, render_tiles
        from pipeline.font_sets import effective_font_set
        from pipeline.render_text_overlay import apply_overlay_eraser_rects, overlay_eraser_rects

        if req.inner_rect[2] < 1 or req.inner_rect[3] < 1 or not req.text.strip():
            raise HTTPException(status_code=400, detail="글자를 그릴 박스가 없습니다.")
        record = app_module._restore_record(req.session_id, req.image_id)
        # 지운 배경은 jpg라 webp·png만 찾는 find_image로는 못 찾는다.
        background = app_module.ensure_restore_preview(record) or Path(record["masked_jpg"])
        if not background.is_file():
            raise HTTPException(status_code=409, detail="글자를 지운 배경이 아직 없습니다. 영역 분석을 먼저 적용하세요.")
        font_set = effective_font_set(app_module.load_session(req.session_id))
        fonts, remaining = pick_candidates(
            candidate_pool(req.text, font_set), req.count, req.exclude, req.favorites, shuffle=req.shuffle,
        )
        image = app_module._read_bgr(str(background))
        apply_overlay_eraser_rects(image, overlay_eraser_rects({"eraser_rects": req.eraser_rects}))
        tiles = render_tiles(
            image, fonts, text=req.text, font_size=req.font_size, inner_rect=req.inner_rect, override=req.override,
            stroke_width=req.stroke_width, vertical=req.vertical, font_set=font_set,
        )
        return {"candidates": tiles, "remaining": remaining}

    # 글자를 칠 때마다 불리므로 페이지 경로와 프로젝트 설정은 project.json이 바뀔 때만 다시 읽는다.
    live_pages: dict[tuple[str, str], tuple[int, dict[str, Any], dict[str, Any]]] = {}

    def live_page(session_id: str, image_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        path = app_module.session_file(session_id)
        stamp = path.stat().st_mtime_ns if path.is_file() else 0
        hit = live_pages.get((session_id, image_id))
        if hit is None or hit[0] != stamp:
            record = app_module._restore_record(session_id, image_id)
            settings = {
                "source_font_scale": app_module.project_font_scale_for_record(record),
                "body_font_pt": app_module.project_body_font_pt_for_record(record),
                "font_set": app_module.project_font_set_for_record(record),
            }
            if len(live_pages) > 32:
                live_pages.clear()
            hit = live_pages[(session_id, image_id)] = (stamp, record, settings)
        return hit[1], hit[2]

    @router.post("/api/overlay/live-text")
    def live_text(req: LiveTextRequest) -> dict[str, Any]:
        """고치는 박스 하나를 최종 렌더러로 그린 투명 그림을 돌려준다. 파일을 저장하지 않고 AI도 부르지 않는다."""
        from pipeline.live_text import shared_client

        record, settings = live_page(req.session_id, req.image_id)
        background = app_module.ensure_restore_preview(record) or Path(record["masked_jpg"])
        if not all(Path(path).is_file() for path in (background, record["integrated_json"], record["regions_json"])):
            raise HTTPException(status_code=409, detail="아직 글자를 입힐 수 없는 페이지입니다. 영역 분석과 번역을 먼저 하세요.")
        try:
            drawn = shared_client()({
                "background": str(background), "integrated_json": str(record["integrated_json"]), "regions_json": str(record["regions_json"]),
                "overlay_guidance": req.overlay_guidance, "key": req.key, "font_path": req.font_path or app_module.DEFAULT_FONT,
                "text": req.text, "vertical": req.vertical, **settings,
            })
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {**drawn, "image": base64.b64encode(drawn["image"]).decode() if drawn["image"] else None}

    # 같은 프로젝트의 내보내기 파일을 두 요청이 겹쳐 쓰지 않게 한다.
    export_locks: dict[str, threading.Lock] = {}

    @router.post("/api/session/{session_id}/export/prepare")
    def prepare_export(session_id: str, req: ExportPrepareRequest) -> dict[str, Any]:
        """내보낼 파일을 먼저 만들고 내려받을 주소를 준다. 화면이 진행과 실패를 앱 안에서 보여 줄 수 있게 받기와 나눴다."""
        lock = export_locks.setdefault(session_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="이 프로젝트의 내보내기 파일을 이미 만들고 있습니다.")
        try:
            if req.kind == "psd":
                path = app_module.build_session_psd_export_zip(session_id)
            elif req.kind == "page_psd":
                path = app_module.build_page_psd_file(session_id, req.image_id)
            else:
                path = app_module.build_session_export_zip(session_id)
        finally:
            lock.release()
        base = app_module.export_directory() / app_module.load_session(session_id)["session_id"]
        relative = Path(path).resolve().relative_to(base.resolve()).as_posix()
        return {"name": Path(path).name, "url": f"/api/session/{quote(session_id)}/export-file?path={quote(relative)}"}

    @router.get("/api/session/{session_id}/export-file")
    def download_export(session_id: str, path: str) -> FileResponse:
        base = (app_module.export_directory() / app_module.load_session(session_id)["session_id"]).resolve()
        target = (base / path).resolve()
        if not target.is_relative_to(base) or target.suffix.lower() not in {".zip", ".psd"}:
            raise HTTPException(status_code=403, detail="내보내기 폴더 밖의 파일은 받을 수 없습니다.")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="내보낸 파일이 없습니다. 다시 내보내 주세요.")
        media = "application/zip" if target.suffix.lower() == ".zip" else "image/vnd.adobe.photoshop"
        return FileResponse(target, media_type=media, filename=target.name)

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
            # 화면을 연 뒤 PNG가 WebP로 바뀌었을 수 있다. 같은 폴더의 같은 이름만 찾는다.
            resolved = find_image(resolved)
        if resolved is None:
            raise HTTPException(status_code=404, detail="File not found")
        return FileResponse(resolved)

    return router
