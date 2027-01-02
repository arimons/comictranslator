"""AI 지우개의 효과음 다시 그리기 분기와 이미지 경로(Codex 포함) 선택."""
import json
import subprocess
import types
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

import app
from pipeline import ai_text_erase as ate
from pipeline import codex_image
from pipeline.image_store import image_file
from pipeline.ai_erase_region import areas_redraw_prompt, redraw_prompt, spread_rect
from tests.test_ai_text_erase import _write_regions
from tests.test_background_restore import _session_with_image, _wait_job


def _setup(tmp_path, monkeypatch):
    img_path = _session_with_image(tmp_path, monkeypatch)
    cv2.imwrite(str(img_path), np.full((200, 160, 3), 255, np.uint8))
    client = TestClient(app.create_app())
    calls = []

    def fake_erase(image, work_dir, *, model, quality="medium", prompt="", **_kw):
        calls.append({"model": model, "quality": quality, "prompt": prompt})
        out = image.copy()
        out[:] = 90
        return out, {"model": model, "quality": quality, "request_size": [image.shape[1], image.shape[0]], "elapsed_sec": 1.0,
                     "input_tokens": 1, "output_tokens": 2, "estimated_cost_usd": 0.01}

    monkeypatch.setattr(ate, "erase_page_text", fake_erase)
    record = app._restore_record("s1", "p1")
    _write_regions(record, [{"region_id": 1, "region_instance_ref": "auto|tg:1", "unboxed_rect": [40, 60, 40, 30]}])
    return client, record, calls


def test_redraw_uses_translation_vertex_and_composites_the_whole_spread_rect(tmp_path, monkeypatch):
    client, record, calls = _setup(tmp_path, monkeypatch)
    json_dir = Path(record["work_dir"]) / "json"
    json_dir.mkdir(parents=True, exist_ok=True)
    (json_dir / f"{Path(record['input_path']).stem}_integrated.json").write_text(json.dumps({"clusters": [
        {"source_region_id": 1, "text": "ドン", "text_translated": "쾅"}]}), encoding="utf-8")

    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1, "mode": "redraw"})
    assert started.status_code == 200, started.text
    job = _wait_job(client, started.json()["job_id"])
    assert job["status"] == "done", job
    assert calls[0]["model"] == "vertex:gemini-nano-banana-3" and calls[0]["quality"] == "medium"
    assert '"쾅"' in calls[0]["prompt"] and "ドン" in calls[0]["prompt"]
    assert job["meta"]["mode"] == "redraw" and job["meta"]["redraw_text"] == "쾅"
    spread = spread_rect([40, 60, 40, 30], 160, 200)
    assert job["meta"]["pending_sfx_rects"] == [spread]
    patch = app._restore_state(record)["patches"][0]
    assert patch["mode"] == "redraw" and patch["redraw_text"] == "쾅" and patch["pending_sfx_rects"] == [spread]
    # 넓힌 사각형 전체가 합성되고(획 마스크가 아님) 그 밖은 원본 그대로다
    mask = cv2.imread(str(Path(record["restore_state_json"]).parent / patch["mask_png"]), cv2.IMREAD_GRAYSCALE)
    cx, cy = patch["rect"][:2]
    sx, sy, sw, sh = spread
    assert (mask[sy - cy:sy - cy + sh, sx - cx:sx - cx + sw] == 255).all()
    assert mask.sum() == 255 * sw * sh


def test_redraw_text_override_and_engine_choice(tmp_path, monkeypatch):
    client, _record, calls = _setup(tmp_path, monkeypatch)
    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1, "mode": "redraw",
                                                          "redraw_text": "두근", "engine": "openai"})
    job = _wait_job(client, started.json()["job_id"])
    assert job["status"] == "done", job
    assert calls[0]["model"] == app.IMAGE_MODEL and '"두근"' in calls[0]["prompt"]


def test_redraw_needs_a_region_and_known_engine(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    assert client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "mode": "redraw"}).status_code == 400
    assert client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1, "engine": "x"}).status_code == 400
    assert client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1, "mode": "paint"}).status_code == 400


def test_estimate_reports_plan_usage_for_codex_and_redraw_texts(tmp_path, monkeypatch):
    client, record, _calls = _setup(tmp_path, monkeypatch)
    json_dir = Path(record["work_dir"]) / "json"
    json_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(record["input_path"]).stem
    (json_dir / f"{stem}_integrated.json").write_text(json.dumps({"clusters": [{"source_region_id": 1, "text": "ドン", "text_translated": "쾅"}]}), encoding="utf-8")
    (json_dir / f"{stem}_overlay_guidance.json").write_text(json.dumps({"regions": {"1": {"text_override": "쾅쾅"}}}), encoding="utf-8")
    res = client.post("/api/restore/ai-erase/estimate", json={"session_id": "s1", "image_id": "p1", "region_id": 1, "mode": "redraw", "engine": "codex"}).json()
    assert res["model"] == codex_image.CODEX_IMAGE_MODEL and res["plan_usage"] is True and res["estimated_cost_usd"] == 0
    assert res["original"] == "ドン" and res["korean"] == "쾅쾅"  # 글자 입히기에서 고친 글이 번역문보다 앞선다


def test_redraw_prompt_lets_model_translate_when_korean_is_empty():
    prompt = redraw_prompt([[10, 20, 30, 40]], [0, 0, 100, 200], "", "ゴゴゴ")
    assert "natural Korean onomatopoeia" in prompt and "ゴゴゴ" in prompt and "left 10%, top 10%" in prompt


def _fake_codex(monkeypatch, tmp_path, out_size):
    gen_dir = tmp_path / "generated"
    gen_dir.mkdir()
    monkeypatch.setattr(codex_image, "GENERATED_DIR", gen_dir)
    monkeypatch.setattr(codex_image, "codex_binary", lambda: "/bin/codex")
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        result = gen_dir / "exec-1.png"
        cv2.imwrite(str(result), np.full((out_size[1], out_size[0], 3), 77, np.uint8))
        Path(command[command.index("-o") + 1]).write_text(f"{result}\n", encoding="utf-8")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return seen


def test_codex_edit_resizes_result_back_to_the_crop(tmp_path, monkeypatch):
    seen = _fake_codex(monkeypatch, tmp_path, (1052, 1495))
    image = np.full((960, 675, 3), 200, np.uint8)
    out, meta = ate.erase_page_text(image, tmp_path / "job", model=codex_image.CODEX_IMAGE_MODEL, prompt="erase")
    assert out.shape == image.shape and int(out[0, 0, 0]) == 77
    assert meta["estimated_cost_usd"] == 0 and meta["response_size"] == [1052, 1495]
    assert "--skip-git-repo-check" in seen["command"] and "erase" in seen["command"][seen["command"].index("-i") - 1]


def test_codex_edit_rejects_a_distorted_ratio(tmp_path, monkeypatch):
    _fake_codex(monkeypatch, tmp_path, (832, 1248))
    try:
        ate.erase_page_text(np.zeros((960, 675, 3), np.uint8), tmp_path / "job", model=codex_image.CODEX_IMAGE_MODEL, prompt="erase")
    except ate.AiEraseError as exc:
        assert "비율" in str(exc)
    else:
        raise AssertionError("비율이 틀어진 결과를 받아들였습니다")


def test_erase_defaults_to_codex_and_falls_back_to_api_model_on_failure(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    used = []

    def flaky(image, work_dir, *, model, quality="medium", prompt="", **_kw):
        used.append(model)
        if model == codex_image.CODEX_IMAGE_MODEL:
            raise ate.AiEraseError("Codex 실행 실패")
        return image.copy(), {"model": model, "quality": quality, "request_size": [1, 1], "elapsed_sec": 1.0,
                              "input_tokens": 1, "output_tokens": 1, "estimated_cost_usd": 0.01}

    monkeypatch.setattr(ate, "erase_page_text", flaky)
    job = _wait_job(client, client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1}).json()["job_id"])
    assert job["status"] == "done", job
    assert used == [codex_image.CODEX_IMAGE_MODEL, app.IMAGE_MODEL]
    assert job["meta"]["fallback"]["to"] == app.IMAGE_MODEL

    # 직접 Codex를 고른 경우는 다른 경로로 넘기지 않고 실패로 알린다
    used.clear()
    job = _wait_job(client, client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1, "engine": "codex"}).json()["job_id"])
    assert job["status"] == "error" and used == [codex_image.CODEX_IMAGE_MODEL]


def test_redraw_layout_is_added_to_the_prompt(tmp_path, monkeypatch):
    client, _record, calls = _setup(tmp_path, monkeypatch)
    job = _wait_job(client, client.post("/api/restore/ai-erase", json={
        "session_id": "s1", "image_id": "p1", "region_id": 1, "mode": "redraw", "redraw_text": "채앵",
        "redraw_layout": "받침 ㅇ을 아래로 떨어뜨려"}).json()["job_id"])
    assert job["status"] == "done", job
    assert "받침 ㅇ을 아래로 떨어뜨려" in calls[0]["prompt"] and job["meta"]["redraw_layout"] == "받침 ㅇ을 아래로 떨어뜨려"


def test_preset_matches_normalize_and_cover_partial_ocr_reads():
    from pipeline.sfx_suggest import normalize_reading, preset_matches

    assert normalize_reading("ギィーン！") == "ギイン"
    assert normalize_reading("どきっ") == "ドキ"
    assert [m["text"] for m in preset_matches("キン")][:2] == ["챙", "채앵"]
    partial = preset_matches("ギ")  # OCR이 「ギン」의 앞 글자만 읽은 경우
    assert any(m["reading"] == "ギン" and m["source"] == "preset_partial" for m in partial)
    assert preset_matches("") == []


def test_sfx_suggest_api_combines_model_candidates_and_presets(tmp_path, monkeypatch):
    client, record, _calls = _setup(tmp_path, monkeypatch)
    from pipeline import gemini_ocr_translate_v5 as ocr

    seen = {}

    def fake_run(paths, prompt, temperature, model=None, max_retries=4):
        seen["paths"], seen["prompt"] = paths, prompt
        return {"reading": "ギィン", "meaning": "칼끼리 부딪힘",
                "candidates": [{"text": "채앵", "note": "금속음", "layout": "받침 ㅇ을 아래로"}, {"text": ""}]}, 1.2

    monkeypatch.setattr(ocr, "_run_model_json", fake_run)
    res = client.post("/api/restore/ai-erase/sfx-suggest", json={"session_id": "s1", "image_id": "p1", "region_id": 1})
    assert res.status_code == 200, res.text
    body = res.json()
    assert len(seen["paths"]) == 2 and "Image 1 is the sound-effect" in seen["prompt"]
    assert body["reading"] == "ギィン" and [c["text"] for c in body["candidates"]] == ["채앵"]
    assert body["candidates"][0]["layout"] == "받침 ㅇ을 아래로"
    assert any(p["text"] == "끼잉" for p in body["presets"])
    assert client.post("/api/restore/ai-erase/sfx-suggest", json={"session_id": "s1", "image_id": "p1", "region_id": 9}).status_code == 404


def test_sfx_suggest_returns_presets_when_the_model_fails(tmp_path, monkeypatch):
    client, record, _calls = _setup(tmp_path, monkeypatch)
    from pipeline import gemini_ocr_translate_v5 as ocr

    json_dir = Path(record["work_dir"]) / "json"
    json_dir.mkdir(parents=True, exist_ok=True)
    (json_dir / f"{Path(record['input_path']).stem}_integrated.json").write_text(json.dumps({"clusters": [{"source_region_id": 1, "text": "ドン"}]}), encoding="utf-8")

    def broken(*_a, **_k):
        raise RuntimeError("quota")

    monkeypatch.setattr(ocr, "_run_model_json", broken)
    body = client.post("/api/restore/ai-erase/sfx-suggest", json={"session_id": "s1", "image_id": "p1", "region_id": 1}).json()
    assert body["candidates"] == [] and "quota" in body["error"] and "쾅" in [c["text"] for c in body["presets"]]


def test_redraw_defaults_to_vertex_and_falls_back_to_codex(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    used = []

    def flaky(image, work_dir, *, model, quality="medium", prompt="", **_kw):
        used.append((model, quality))
        if model == "vertex:gemini-nano-banana-3":
            raise ate.AiEraseError("Vertex 429")
        return image.copy(), {"model": model, "quality": quality, "request_size": [1, 1], "elapsed_sec": 1.0,
                              "input_tokens": 1, "output_tokens": 1, "estimated_cost_usd": 0.0}

    monkeypatch.setattr(ate, "erase_page_text", flaky)
    job = _wait_job(client, client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1, "mode": "redraw", "redraw_text": "챙"}).json()["job_id"])
    assert job["status"] == "done", job
    assert used == [("vertex:gemini-nano-banana-3", "medium"), (codex_image.CODEX_IMAGE_MODEL, "medium")]
    assert job["meta"]["fallback"]["to"] == codex_image.CODEX_IMAGE_MODEL


def test_sfx_presets_api_lists_the_reference_table(tmp_path, monkeypatch):
    _session_with_image(tmp_path, monkeypatch)
    body = TestClient(app.create_app()).get("/api/sfx/presets").json()
    gin = next(e for e in body["entries"] if e["reading"] == "ギン")
    assert {"text": "챙", "note": "칼끼리 맞부딪힘"} in gin["items"]  # 어휘집이 자라면 앞자리는 바뀐다


def _area_patches(record):
    return [p for p in app._restore_state(record)["patches"] if p.get("scope") == "area"]


def test_area_redraw_pairs_each_rect_with_its_korean_and_keeps_one_patch_per_effect(tmp_path, monkeypatch):
    client, record, calls = _setup(tmp_path, monkeypatch)
    base = {"session_id": "s1", "image_id": "p1", "mode": "redraw"}
    first, second = [10, 120, 50, 40], [100, 150, 30, 30]

    def run(**extra):
        job = _wait_job(client, client.post("/api/restore/ai-erase", json={**base, **extra}).json()["job_id"])
        assert job["status"] == "done", job
        return job

    job = run(areas=[{"rect": first, "korean": "챙", "original": "ギン"}, {"rect": second, "korean": "쿵", "layout": "아래로 기울여"}])
    assert len(calls) == 1  # 여러 효과음도 이미지 요청은 한 번
    line1, line2 = [line for line in calls[0]["prompt"].splitlines() if line[:2] in ("1.", "2.")]
    assert '"챙"' in line1 and "ギン" in line1 and "쿵" not in line1
    assert '"쿵"' in line2 and "아래로 기울여" in line2 and "챙" not in line2
    assert "region_id" not in job["meta"]

    patches = _area_patches(record)
    assert [(p["area_rects"], p["redraw_text"]) for p in patches] == [([first], "챙"), ([second], "쿵")]
    for patch, rect in zip(patches, (first, second)):
        sx, sy, sw, sh = spread_rect(rect, 160, 200)
        mask = cv2.imread(str(Path(record["restore_state_json"]).parent / patch["mask_png"]), cv2.IMREAD_GRAYSCALE)
        cx, cy = patch["rect"][:2]
        assert (mask[sy - cy:sy - cy + sh, sx - cx:sx - cx + sw] == 255).all() and mask.sum() == 255 * sw * sh

    # 쪽 전체 AI 지움을 적용해도 효과음 패치는 남는다
    _wait_job(client, client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "engine": "openai"}).json()["job_id"])
    assert len(_area_patches(record)) == 2
    # 하나만 다시 그리면 그 효과음만 교체된다
    run(areas=[{"rect": [12, 122, 50, 40], "korean": "채앵"}])
    assert sorted(p["redraw_text"] for p in _area_patches(record)) == ["채앵", "쿵"]
    # 영역이 모두 사라져도(재분석) 사각형 패치는 정리하지 않는다
    _write_regions(record, [])
    app.sync_page_patches_with_regions(record)
    assert len(_area_patches(record)) == 2


def test_area_patches_undo_one_by_one_or_by_job(tmp_path, monkeypatch):
    client, record, _calls = _setup(tmp_path, monkeypatch)
    # 겹치는 사각형도 같은 작업 안에서는 서로 밀어내지 않는다
    body = {"session_id": "s1", "image_id": "p1", "mode": "redraw", "areas": [
        {"rect": [10, 20, 60, 60], "korean": "쾅"}, {"rect": [15, 25, 40, 40], "korean": "퍽"}, {"rect": [100, 150, 30, 30], "korean": "쿵"}]}
    job = _wait_job(client, client.post("/api/restore/ai-erase", json=body).json()["job_id"])
    assert job["status"] == "done", job
    patches = _area_patches(record)
    assert [p["redraw_text"] for p in patches] == ["쾅", "퍽", "쿵"]
    undo = lambda pid: client.post("/api/restore/patch/remove", json={"session_id": "s1", "image_id": "p1", "patch_id": pid})  # noqa: E731
    assert undo(patches[1]["id"]).status_code == 200
    assert [p["redraw_text"] for p in _area_patches(record)] == ["쾅", "쿵"]
    assert undo(job["job_id"]).status_code == 200
    assert _area_patches(record) == []


def test_area_redraw_rejects_unusable_rects_and_estimates_crop(tmp_path, monkeypatch):
    client, _record, calls = _setup(tmp_path, monkeypatch)
    base = {"session_id": "s1", "image_id": "p1", "mode": "redraw"}
    good = {"rect": [10, 120, 50, 40], "korean": "쾅"}
    for areas in ([good, {"rect": [500, 500, 20, 20]}], [{"rect": [0, 0, 3, 3]}], [good] * 9):
        assert client.post("/api/restore/ai-erase", json={**base, "areas": areas}).status_code == 400
    assert calls == []
    est = client.post("/api/restore/ai-erase/estimate", json={**base, "areas": [good]}).json()
    assert est["crop_size"][0] <= 160 and est["estimated_cost_usd"] > 0


def test_areas_prompt_lets_model_translate_only_the_blank_one():
    prompt = areas_redraw_prompt([
        {"rect": [0, 0, 50, 50], "korean": "쾅", "original": "", "layout": ""},
        {"rect": [50, 50, 50, 50], "korean": "", "original": "ゴゴゴ", "layout": ""}], [0, 0, 100, 100])
    lines = prompt.splitlines()
    assert "natural Korean onomatopoeia" not in lines[1] and "natural Korean onomatopoeia" in lines[2] and "ゴゴゴ" in lines[2]


def test_sfx_suggest_accepts_drawn_rects(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    from pipeline import gemini_ocr_translate_v5 as ocr

    monkeypatch.setattr(ocr, "_run_model_json", lambda paths, prompt, t, model=None, max_retries=4: ({"reading": "ドン", "candidates": [{"text": "쾅"}]}, 0.5))
    body = client.post("/api/restore/ai-erase/sfx-suggest", json={"session_id": "s1", "image_id": "p1", "rects": [[10, 120, 50, 40]], "original": "ド"}).json()
    assert body["reading"] == "ドン" and body["original"] == "ド" and body["candidates"][0]["text"] == "쾅"


def test_area_redraw_sits_below_speech_bubbles_in_preview_final_and_psd(tmp_path, monkeypatch):
    from pipeline.background_restore import apply_restore_patches, bubble_shapes
    from pipeline.psd_exporter import _build_restore_patches_rgba

    client, record, _calls = _setup(tmp_path, monkeypatch)
    bubble = {"region_id": 2, "region_instance_ref": "auto|tg:2", "type": "bubble", "bubble_rect": [60, 20, 40, 60],
              "polygon": [[60, 20], [100, 20], [100, 80], [60, 80]]}
    _write_regions(record, [bubble])
    Path(record["masked_jpg"]).parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(record["masked_jpg"], np.full((200, 160, 3), 255, np.uint8))
    body = {"session_id": "s1", "image_id": "p1", "mode": "redraw", "areas": [{"rect": [20, 10, 70, 90], "korean": "콰앙"}]}

    job = _wait_job(client, client.post("/api/restore/ai-erase", json=body).json()["job_id"])
    assert job["status"] == "done", job
    preview = cv2.imread(str(image_file(Path(record["restore_dir"]) / "preview")))
    state = Path(record["restore_state_json"])
    rendered = np.full((200, 160, 3), 255, np.uint8)
    # 재분석 뒤에도 효과음은 영역 목록(allowed_rects)에 없다고 잘리지 않는다
    apply_restore_patches(rendered, state, allowed_rects=[[60, 20, 40, 60]], bubbles=bubble_shapes({"regions": [bubble]}))
    psd = _build_restore_patches_rgba(state, (200, 160), allowed_rects=[], bubbles=bubble_shapes({"regions": [bubble]}))
    app.sync_page_patches_with_regions(record)
    after_reanalysis = cv2.imread(str(image_file(Path(record["restore_dir"]) / "preview")))
    for image in (preview, rendered, after_reanalysis):
        assert (image[20:81, 60:86] == 255).all()  # 말풍선은 지우기 결과 그대로
        assert (image[30:90, 25:50] == 90).all()  # 바깥은 다시 그린 그림
    assert (psd[20:81, 60:86, 3] == 0).all() and (psd[30:90, 25:50, 3] == 255).all()


def test_title_and_watermark_patches_survive_reanalysis(tmp_path, monkeypatch):
    """머리글 제목·워터마크 패치는 대사 영역과 짝이 없으므로, 영역을 다시 적용해도 남고 잘리지 않는다."""
    from pipeline.background_restore import apply_restore_patches

    client, record, _calls = _setup(tmp_path, monkeypatch)
    base = Path(record["restore_state_json"]).parent
    (base / "patches").mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(base / "patches/p.png"), np.full((20, 50, 3), 30, np.uint8))
    cv2.imwrite(str(base / "patches/m.png"), np.full((20, 50), 255, np.uint8))

    def patch(job_id, y):
        return {"id": f"{job_id}_1", "job_id": job_id, "engine": "ai-erase", "rect": [5, y, 50, 20], "region_rect": [5, y, 50, 20],
                "patch_png": "patches/p.png", "mask_png": "patches/m.png"}

    app._update_restore_state(record, patches=[patch("1_ai-erase_sitemark", 5), patch("1_ai-erase_title", 120), patch("1_ai-erase", 160)])
    app.sync_page_patches_with_regions(record)
    page = np.full((200, 160, 3), 255, np.uint8)
    assert apply_restore_patches(page, Path(record["restore_state_json"]), allowed_rects=[[100, 100, 10, 10]]) == 3
    assert (page[5:25, 5:55] == 30).all() and (page[120:140, 5:55] == 30).all()


def test_ai_art_is_its_own_layer_under_living_balloons(tmp_path):
    """영역을 지우면 AI 그림(글자만 지운 것 포함)이 보이고, 살아 있는 말풍선 자리에는 얹지 않는다. 쪽을 한 번에 지운 묶음 조각만 영역을 따른다."""
    import json

    import cv2
    import numpy as np

    from pipeline.background_restore import apply_restore_patches
    from pipeline.psd_exporter import _build_restore_patches_rgba

    cv2.imwrite(str(tmp_path / "art.png"), np.zeros((20, 20, 3), np.uint8))
    cv2.imwrite(str(tmp_path / "mask.png"), np.full((20, 20), 255, np.uint8))
    base = {"engine": "ai-erase", "patch_png": "art.png", "mask_png": "mask.png"}
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"patches": [
        {**base, "id": "drawn", "rect": [10, 10, 20, 20], "region_id": 1, "region_rect": [10, 10, 20, 20], "mode": "redraw", "redraw_text": "생긋"},
        {**base, "id": "erased", "rect": [60, 10, 20, 20], "region_id": 2, "region_rect": [60, 10, 20, 20]},
        {**base, "id": "batch", "rect": [10, 60, 20, 20], "pending_sfx_rects": []},
        {**base, "id": "batch2", "rect": [60, 60, 20, 20], "mask_png": "half.png"},
    ]}))
    half = np.full((20, 20), 255, np.uint8)
    half[:, :2] = 0
    cv2.imwrite(str(tmp_path / "half.png"), half)
    page = np.full((100, 100, 3), 255, np.uint8)
    apply_restore_patches(page, state, allowed_rects=[[0, 80, 5, 5]])
    psd = _build_restore_patches_rgba(state, (100, 100), allowed_rects=[[0, 80, 5, 5]])
    assert page[20, 20].max() == 0 and page[20, 70].max() == 0 and page[70, 70].min() == 255
    assert psd[20, 20, 3] == 255 and psd[20, 70, 3] == 255 and psd[70, 70, 3] == 0
    # 영역이 살아 있으면 그 자리는 앱의 바탕과 글자가 맡는다. 글자만 지운 그림은 앱 글자의 바탕이라 남는다
    balloons = [[[5, 5], [95, 5], [95, 35], [5, 35]]]
    page = np.full((100, 100, 3), 255, np.uint8)
    apply_restore_patches(page, state, allowed_rects=[], bubbles=balloons)
    psd = _build_restore_patches_rgba(state, (100, 100), allowed_rects=[], bubbles=balloons)
    assert page[20, 20].min() == 255 and page[20, 70].max() == 0
    assert psd[20, 20, 3] == 0 and psd[20, 70, 3] == 255
