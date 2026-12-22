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
from pipeline.ai_erase_region import redraw_prompt, spread_rect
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
    assert body["candidates"] == [] and "quota" in body["error"] and body["presets"][0]["text"] == "쾅"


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
    assert gin["items"][0] == {"text": "챙", "note": "칼끼리 맞부딪힘"}


def test_area_redraw_uses_drawn_rects_without_a_region_and_survives_reanalysis(tmp_path, monkeypatch):
    client, record, calls = _setup(tmp_path, monkeypatch)
    body = {"session_id": "s1", "image_id": "p1", "mode": "redraw", "rects": [[10, 120, 50, 40], [100, 150, 30, 30]],
            "redraw_text": "챙", "redraw_original": "ギン"}
    job = _wait_job(client, client.post("/api/restore/ai-erase", json=body).json()["job_id"])
    assert job["status"] == "done", job
    assert "these areas, which together form one sound effect" in calls[0]["prompt"] and "ギン" in calls[0]["prompt"]
    meta = job["meta"]
    assert meta["scope"] == "area" and meta["area_rects"] == [[10, 120, 50, 40], [100, 150, 30, 30]]
    assert "region_id" not in meta and len(meta["pending_sfx_rects"]) == 2
    patch = app._restore_state(record)["patches"][0]
    assert patch["scope"] == "area" and patch.get("region_id") is None

    # 쪽 전체 AI 지움을 적용해도 사각형 패치는 남고, 같은 자리를 다시 그리면 그 패치만 교체된다
    job2 = _wait_job(client, client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "engine": "openai"}).json()["job_id"])
    assert job2["status"] == "done", job2
    assert sorted(p.get("scope") or "" for p in app._restore_state(record)["patches"]) == ["area", "page"]
    job3 = _wait_job(client, client.post("/api/restore/ai-erase", json={**body, "rects": [[12, 122, 50, 40]]}).json()["job_id"])
    assert job3["status"] == "done", job3
    areas = [p for p in app._restore_state(record)["patches"] if p.get("scope") == "area"]
    assert len(areas) == 1 and areas[0]["area_rects"] == [[12, 122, 50, 40]]

    # 영역이 모두 사라져도(재분석) 사각형 패치는 정리하지 않는다
    _write_regions(record, [])
    app.prune_stale_region_ai_patches(record)
    assert any(p.get("scope") == "area" for p in app._restore_state(record)["patches"])


def test_area_redraw_rejects_tiny_or_outside_rects_and_estimates_crop(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    bad = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "mode": "redraw", "rects": [[500, 500, 20, 20], [0, 0, 3, 3]]})
    assert bad.status_code == 400
    est = client.post("/api/restore/ai-erase/estimate", json={"session_id": "s1", "image_id": "p1", "mode": "redraw", "rects": [[10, 120, 50, 40]], "redraw_original": "ドン"}).json()
    assert est["original"] == "ドン" and est["presets"][0]["text"] == "쾅" and est["crop_size"][0] <= 160


def test_sfx_suggest_accepts_drawn_rects(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    from pipeline import gemini_ocr_translate_v5 as ocr

    monkeypatch.setattr(ocr, "_run_model_json", lambda paths, prompt, t, model=None, max_retries=4: ({"reading": "ドン", "candidates": [{"text": "쾅"}]}, 0.5))
    body = client.post("/api/restore/ai-erase/sfx-suggest", json={"session_id": "s1", "image_id": "p1", "rects": [[10, 120, 50, 40]], "original": "ド"}).json()
    assert body["reading"] == "ドン" and body["original"] == "ド" and body["candidates"][0]["text"] == "쾅"
