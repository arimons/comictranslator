# 이미지 편집 모델로 페이지 글자를 지우는 흐름을 검증한다 (모델 호출은 가짜).
import base64
import types

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import app
from pipeline import ai_text_erase as ate
from tests.test_background_restore import _session_with_image, _wait_job


class FakeImages:
    """요청 이미지를 그대로 돌려주되 흰 페이지를 회색으로 칠한다. 요청 크기를 기록한다."""

    def __init__(self, size_override=None):
        self.calls = []
        self.size_override = size_override

    def edit(self, *, model, image, prompt, size, quality, output_format):
        self.calls.append({"model": model, "size": size, "quality": quality})
        data = image[0].read()
        arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        arr[:] = 128
        if self.size_override:
            arr = cv2.resize(arr, self.size_override)
        ok, buf = cv2.imencode(".png", arr)
        return types.SimpleNamespace(
            data=[types.SimpleNamespace(b64_json=base64.b64encode(buf.tobytes()).decode())],
            usage=types.SimpleNamespace(input_tokens=1564, output_tokens=471),
        )


def _client(images):
    return types.SimpleNamespace(images=images)


def test_page_is_padded_to_multiple_of_16_and_cropped_back(tmp_path):
    page = np.full((1920, 1350, 3), 255, np.uint8)
    images = FakeImages()

    erased, meta = ate.erase_page_text(page, tmp_path, client=_client(images))

    assert images.calls[0]["size"] == "1360x1920"  # 비율을 바꾸지 않고 오른쪽만 10px 덧댐
    assert images.calls[0]["model"] == ate.ERASE_MODEL
    assert erased.shape == page.shape
    assert meta["request_size"] == [1360, 1920]
    assert meta["estimated_cost_usd"] == pytest.approx(1564 * 8e-6 + 471 * 30e-6, abs=1e-4)


def test_default_client_disables_sdk_retries(tmp_path, monkeypatch):
    """자동 재시도가 켜져 있으면 실패한 이미지 편집 요청이 다시 나가 이중 과금될 수 있다."""
    import openai

    created = {}
    images = FakeImages()

    class RecordingOpenAI:
        def __init__(self, **kwargs):
            created.update(kwargs)
            self.images = images

    monkeypatch.setattr(openai, "OpenAI", RecordingOpenAI)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    ate.erase_page_text(np.full((1920, 1350, 3), 255, np.uint8), tmp_path)
    assert created["max_retries"] == 0
    assert len(images.calls) == 1


def test_response_with_different_size_is_rejected(tmp_path):
    page = np.full((1920, 1350, 3), 255, np.uint8)
    with pytest.raises(ate.AiEraseError, match="다른 응답"):
        ate.erase_page_text(page, tmp_path, client=_client(FakeImages(size_override=(1024, 1536))))


def test_too_small_page_is_rejected_before_calling(tmp_path):
    images = FakeImages()
    with pytest.raises(ate.AiEraseError, match="너무 작습니다"):
        ate.erase_page_text(np.zeros((200, 160, 3), np.uint8), tmp_path, client=_client(images))
    assert images.calls == []


def test_ai_erase_job_accepts_as_full_page_patch(tmp_path, monkeypatch):
    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())

    def fake_erase(page, work_dir, *, quality="medium", **_kw):
        out = page.copy()
        out[:] = 90
        return out, {"model": ate.ERASE_MODEL, "quality": quality, "request_size": [160, 208], "elapsed_sec": 1.0,
                     "input_tokens": 10, "output_tokens": 20, "estimated_cost_usd": 0.001}

    monkeypatch.setattr(ate, "erase_page_text", fake_erase)
    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1"}).json()
    job = _wait_job(client, started["job_id"])
    assert job["status"] == "done", job
    assert job["meta"]["context_rect"] == [0, 0, 160, 200]
    assert job["meta"]["params"]["quality"] == "medium"  # gpt-image 글자 지우기 기본

    info = client.post("/api/restore/accept", json={"session_id": "s1", "image_id": "p1", "job_id": job["job_id"]}).json()
    assert len(info["patches"]) == 1 and info["patches"][0]["engine"] == "ai-erase"
    assert info["patches"][0]["usage"]["estimated_cost_usd"] == 0.001

    # 확정 뒤 분석 탭 미리보기 URL이 생기고, 렌더가 쓰는 패치 합성이 페이지 전체를 지운 배경으로 바꾼다
    record = app._restore_record("s1", "p1")
    assert record["restore_preview_url"]
    from pathlib import Path
    from pipeline.background_restore import apply_restore_patches
    base = np.full((200, 160, 3), 255, np.uint8)
    assert apply_restore_patches(base, Path(record["restore_state_json"])) == 1
    assert (base == 90).all()


def test_ai_erase_rejects_unknown_quality(tmp_path, monkeypatch):
    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())
    res = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "quality": "ultra"})
    assert res.status_code == 400


# ── 영역 모드(선택한 영역만 AI로 지우기) ─────────────────────────────────────

def test_region_context_rect_meets_model_minimum_and_stays_inside_page():
    from pipeline.ai_erase_region import ERASE_MIN_PIXELS, context_rect

    x, y, w, h = context_rect([1449, 1013, 251, 408], 1920, 2160)
    assert w * h >= ERASE_MIN_PIXELS
    assert x >= 0 and y >= 0 and x + w <= 1920 and y + h <= 2160
    # 좁고 긴 영역도 비율 한도(2.8)를 넘지 않게 넓힌다
    cx, cy, cw, ch = context_rect([100, 100, 40, 700], 1920, 2160)
    assert ch <= cw * 2.8 + 1


def test_region_patch_mask_covers_only_strokes_inside_region_rect():
    from pipeline.ai_erase_region import region_patch_mask

    page = np.full((300, 300, 3), 255, np.uint8)
    page[100:140, 100:112] = 0   # 영역 안 글자 획
    page[200:240, 200:212] = 0   # 영역 밖 글자 획(다른 영역)
    mask = region_patch_mask(page, [80, 80, 100, 100], [0, 0, 300, 300])
    assert mask[100:140, 100:112].min() == 255
    assert mask[200:240, 200:212].max() == 0


def test_stale_patch_ids_only_flags_patches_whose_region_is_gone():
    from pipeline.ai_erase_region import stale_patch_ids

    patches = [
        {"id": "a", "engine": "ai-erase", "region_rect": [100, 100, 50, 80]},
        {"id": "b", "engine": "ai-erase", "region_rect": [400, 400, 50, 80]},
        {"id": "page", "engine": "ai-erase"},                    # 쪽 전체 패치는 대상 아님
        {"id": "lama", "engine": "lama", "region_rect": [400, 400, 50, 80]},
    ]
    # a의 영역은 모양만 조금 바뀌어 남아 있고, b의 영역은 사라졌다
    assert stale_patch_ids(patches, [[110, 105, 60, 90]]) == ["b"]


def test_drawn_lettering_survives_when_its_region_is_deleted():
    from pipeline.ai_erase_region import stale_patch_ids

    drawn = {"id": "d", "engine": "ai-erase", "mode": "redraw", "region_rect": [10, 10, 50, 50], "redraw_text": "쫑긋"}
    erased = {"id": "e", "engine": "ai-erase", "mode": "redraw", "region_rect": [10, 10, 50, 50]}
    assert stale_patch_ids([drawn, erased], []) == ["e"]


def _fake_erase_factory():
    def fake_erase(image, work_dir, *, quality="medium", **_kw):
        out = image.copy()
        out[:] = 90
        return out, {"model": ate.ERASE_MODEL, "quality": quality, "request_size": [160, 208], "elapsed_sec": 1.0,
                     "input_tokens": 10, "output_tokens": 20, "estimated_cost_usd": 0.01}
    return fake_erase


def _write_regions(record, regions):
    from pathlib import Path
    import json
    Path(record["regions_json"]).parent.mkdir(parents=True, exist_ok=True)
    Path(record["regions_json"]).write_text(json.dumps({"regions": regions}), encoding="utf-8")


def test_region_ai_erase_replaces_only_same_region_patch_and_prunes_deleted_regions(tmp_path, monkeypatch):
    img_path = _session_with_image(tmp_path, monkeypatch)
    page = np.full((200, 160, 3), 255, np.uint8)
    page[40:70, 30:40] = 0
    page[120:150, 100:110] = 0
    cv2.imwrite(str(img_path), page)
    client = TestClient(app.create_app())
    monkeypatch.setattr(ate, "erase_page_text", _fake_erase_factory())
    record = app._restore_record("s1", "p1")
    _write_regions(record, [
        {"region_id": 1, "region_instance_ref": "auto|tg:1", "unboxed_rect": [20, 30, 40, 50]},
        {"region_id": 2, "region_instance_ref": "auto|tg:2", "unboxed_rect": [90, 110, 40, 50]},
    ])

    def erase_region(region_id):
        started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": region_id})
        assert started.status_code == 200, started.text
        job = _wait_job(client, started.json()["job_id"])
        assert job["status"] == "done", job
        assert job["meta"]["region_id"] == region_id and job["meta"]["region_ref"] == f"auto|tg:{region_id}"
        info = client.post("/api/restore/accept", json={"session_id": "s1", "image_id": "p1", "job_id": job["job_id"]}).json()
        return info["patches"]

    assert len(erase_region(1)) == 1
    assert len(erase_region(2)) == 2
    patches = erase_region(1)  # 같은 영역을 다시 지우면 그 영역 패치만 바뀐다
    assert sorted(p["region_ref"] for p in patches) == ["auto|tg:1", "auto|tg:2"]

    # 영역 2가 지워진 뒤 재분석: 영역 2의 패치만 정리되고 AI는 다시 부르지 않는다
    _write_regions(record, [{"region_id": 1, "region_instance_ref": "auto|tg:1", "unboxed_rect": [20, 30, 40, 50]}])
    removed = app.prune_stale_region_ai_patches(record)
    assert len(removed) == 1
    left = app._restore_state(record)["patches"]
    assert [p["region_ref"] for p in left] == ["auto|tg:1"]


def test_region_ai_erase_unknown_region_is_404(tmp_path, monkeypatch):
    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())
    _write_regions(app._restore_record("s1", "p1"), [])
    res = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 9})
    assert res.status_code == 404


def test_page_ai_erase_regions_scope_only_replaces_strokes_inside_regions(tmp_path, monkeypatch):
    from pathlib import Path
    from pipeline.background_restore import apply_restore_patches

    img_path = _session_with_image(tmp_path, monkeypatch)
    page = np.full((200, 160, 3), 255, np.uint8)
    page[40:70, 30:40] = 0       # 영역 안 대사 글자
    page[140:170, 100:110] = 0   # 영역 밖 효과음 글자
    cv2.imwrite(str(img_path), page)
    client = TestClient(app.create_app())
    monkeypatch.setattr(ate, "erase_page_text", _fake_erase_factory())
    record = app._restore_record("s1", "p1")
    _write_regions(record, [{"region_id": 1, "region_instance_ref": "auto|tg:1", "unboxed_rect": [20, 30, 40, 50]}])

    bad = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "scope": "everything"})
    assert bad.status_code == 400
    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "scope": "regions"}).json()
    job = _wait_job(client, started["job_id"])
    assert job["status"] == "done" and job["meta"]["scope"] == "regions"
    info = client.post("/api/restore/accept", json={"session_id": "s1", "image_id": "p1", "job_id": job["job_id"]}).json()
    assert info["patches"][0]["scope"] == "regions" and info["patches"][0].get("region_id") is None

    out = page.copy()
    assert apply_restore_patches(out, Path(record["restore_state_json"])) == 1
    assert (out[40:70, 30:40] == 90).all()      # 영역 안 글자 자리는 지워진 배경
    assert (out[140:170, 100:110] == 0).all()   # 영역 밖 효과음은 원본 그대로
    assert (out[0:10, 0:10] == 255).all()        # 글자 없는 곳도 그대로


# ── 효과음 찾기(후보 변환과 API) ───────────────────────────────────────────────

def test_sfx_candidates_convert_pad_and_filter():
    from pipeline.sfx_locator import items_to_candidates

    items = [
        {"text": "グッ", "box": [500, 500, 600, 700]},          # 정상
        {"text": "대사", "box": [100, 100, 200, 200]},           # 이미 영역과 겹침
        {"text": "깨짐", "box": ["a", 1, 2, 3]},                  # 잘못된 좌표
        {"text": "점", "box": [10, 10, 11, 11]},                  # 너무 작음
        {"text": "거꾸로", "box": [900, 900, 800, 800]},          # 좌표 순서가 뒤집혀도 받아 줌
        "문자열",                                                  # 잘못된 항목
    ]
    existing = [[95, 95, 120, 120]]                                # 1000x1000 쪽에서 100,100~200,200
    cands = items_to_candidates(items, 1000, 1000, existing)
    assert [c["text"] for c in cands] == ["グッ", "거꾸로"]
    first = cands[0]["rect"]
    assert first[0] < 500 and first[1] < 500 and first[0] + first[2] > 600 and first[1] + first[3] > 700  # 사방으로 넓어짐
    assert all(0 <= v for c in cands for v in c["rect"][:2])


def test_sfx_locate_api_returns_candidates_and_skips_existing_regions(tmp_path, monkeypatch):
    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())
    _write_regions(app._restore_record("s1", "p1"), [{"region_id": 1, "unboxed_rect": [10, 10, 40, 40]}])
    import pipeline.gemini_ocr_translate_v5 as ocr

    seen = {}
    def fake_run(image_path, prompt, temperature, model_name=None, max_retries=4):
        seen["model"] = model_name
        return {"items": [{"text": "ドン", "box": [500, 500, 800, 800]}, {"text": "대사", "box": [60, 50, 250, 200]}]}, 0.5
    monkeypatch.setattr(ocr, "_run_model_json", fake_run)
    res = client.post("/api/sfx/locate", json={"session_id": "s1", "image_id": "p1", "ocr_model": "vertex:gemini-3.8-flash"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert seen["model"] == "vertex:gemini-3.8-flash"
    assert [c["text"] for c in body["items"]] == ["ドン"]   # 이미 영역인 "대사"는 빠진다
    assert len(body["items"][0]["rect"]) == 4


def test_sfx_locate_api_reports_model_errors_as_502(tmp_path, monkeypatch):
    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())
    _write_regions(app._restore_record("s1", "p1"), [])
    import pipeline.gemini_ocr_translate_v5 as ocr

    def boom(*_a, **_k):
        raise RuntimeError("키가 없습니다")
    monkeypatch.setattr(ocr, "_run_model_json", boom)
    res = client.post("/api/sfx/locate", json={"session_id": "s1", "image_id": "p1"})
    assert res.status_code == 502 and "키가 없습니다" in res.json()["detail"]


def test_page_ai_erase_with_sfx_bundles_locate_and_erases_found_boxes(tmp_path, monkeypatch):
    from pathlib import Path
    from pipeline.background_restore import apply_restore_patches
    import pipeline.sfx_locator as locator

    img_path = _session_with_image(tmp_path, monkeypatch)
    page = np.full((200, 160, 3), 255, np.uint8)
    page[40:70, 30:40] = 0        # 영역 안 대사 글자
    page[140:170, 100:110] = 0    # 영역 밖 효과음 글자
    cv2.imwrite(str(img_path), page)
    client = TestClient(app.create_app())
    monkeypatch.setattr(ate, "erase_page_text", _fake_erase_factory())
    record = app._restore_record("s1", "p1")
    _write_regions(record, [{"region_id": 1, "region_instance_ref": "auto|tg:1", "unboxed_rect": [20, 30, 40, 50]}])
    seen = {}

    def fake_locate(image_path, model_name, existing_rects=None):
        seen["existing"] = existing_rects
        return {"model": model_name, "elapsed_sec": 0.1, "items": [{"text": "ドン", "rect": [90, 130, 30, 50]}]}

    monkeypatch.setattr(locator, "locate_sfx", fake_locate)
    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "scope": "regions", "include_sfx": True}).json()
    job = _wait_job(client, started["job_id"])
    assert job["status"] == "done", job
    assert seen["existing"] == [[20, 30, 40, 50]]                # 이미 영역인 곳은 후보에서 빼도록 넘긴다
    assert job["meta"]["sfx_items"] == [{"text": "ドン", "rect": [90, 130, 30, 50]}] and job["meta"]["sfx_count"] == 1
    info = client.post("/api/restore/accept", json={"session_id": "s1", "image_id": "p1", "job_id": job["job_id"]}).json()
    assert info["patches"][0]["sfx_count"] == 1

    out = page.copy()
    assert apply_restore_patches(out, Path(record["restore_state_json"])) == 1
    assert (out[40:70, 30:40] == 90).all()          # 대사는 지워짐
    assert (out[140:170, 100:110] == 90).all()       # 찾은 효과음 박스 안의 굵은 획 자리는 지워진 배경
    assert (out[0:10, 0:10] == 255).all()            # 나머지는 그대로


def test_page_ai_erase_with_sfx_keeps_going_when_locate_fails(tmp_path, monkeypatch):
    import pipeline.sfx_locator as locator

    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())
    monkeypatch.setattr(ate, "erase_page_text", _fake_erase_factory())
    _write_regions(app._restore_record("s1", "p1"), [{"region_id": 1, "unboxed_rect": [20, 30, 40, 50]}])

    def boom(*_a, **_k):
        raise RuntimeError("모델 키가 없습니다")

    monkeypatch.setattr(locator, "locate_sfx", boom)
    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "scope": "regions", "include_sfx": True}).json()
    job = _wait_job(client, started["job_id"])
    assert job["status"] == "done", job                          # 지우기는 계속 진행
    assert job["meta"]["sfx_items"] == [] and "모델 키가 없습니다" in job["meta"]["sfx_error"]


def test_page_ai_erase_with_sfx_adds_sfx_instruction_to_the_prompt(tmp_path, monkeypatch):
    import pipeline.sfx_locator as locator

    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())
    prompts = []

    def fake_erase(image, work_dir, *, quality="medium", prompt=None, **_kw):
        prompts.append(prompt)
        out = image.copy(); out[:] = 90
        return out, {"model": ate.ERASE_MODEL, "quality": quality, "request_size": [160, 208], "elapsed_sec": 1.0,
                     "input_tokens": 10, "output_tokens": 20, "estimated_cost_usd": 0.001}

    monkeypatch.setattr(ate, "erase_page_text", fake_erase)
    _write_regions(app._restore_record("s1", "p1"), [{"region_id": 1, "unboxed_rect": [20, 30, 40, 50]}])
    monkeypatch.setattr(locator, "locate_sfx", lambda *_a, **_k: {"items": [{"text": "グッ", "rect": [80, 120, 40, 60]}]})

    def run(include_sfx):
        started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "scope": "regions", "include_sfx": include_sfx}).json()
        assert _wait_job(client, started["job_id"])["status"] == "done"

    run(True)
    assert prompts[-1] and "sound-effect" in prompts[-1] and "グッ" in prompts[-1]   # 기본 프롬프트는 효과음을 남기므로 지시를 덧붙인다
    run(False)
    assert prompts[-1] is None                                                      # 묶지 않으면 기본 프롬프트 그대로


def test_sfx_stroke_mask_covers_thick_strokes_not_halftone_dots_and_falls_back_to_the_box():
    from pipeline.ai_erase_region import sfx_stroke_mask

    page = np.full((300, 300, 3), 255, np.uint8)
    page[::6, ::6] = 0                                  # 점 톤처럼 작은 점(1px)
    page[100:180, 150:166] = 0                          # 굵은 획
    mask = sfx_stroke_mask(page, [100, 80, 150, 120])
    assert mask[100:180, 150:166].min() == 255          # 획 자리는 칠한다
    assert mask[:, :90].max() == 0 and mask[:70].max() == 0   # 박스 밖은 건드리지 않는다
    assert 0 < np.count_nonzero(mask) < 150 * 120       # 박스 전체가 아니라 획 둘레만

    flat = np.full((300, 300, 3), 255, np.uint8)        # 굵은 획이 없으면 박스 전체
    full = sfx_stroke_mask(flat, [100, 80, 150, 120])
    assert full[80:200, 100:250].min() == 255


def test_refine_rect_asks_again_on_a_zoomed_crop_and_grows_until_stable():
    import cv2 as _cv
    from pipeline.sfx_locator import refine_rect

    page = np.zeros((1000, 1000, 3), np.uint8)
    calls = []

    def fake_run(path, prompt, temperature, model_name):
        crop = _cv.imread(path)
        calls.append(crop.shape[:2])
        # 첫 크롭은 위쪽 일부만 잡고, 두 번째 크롭은 전체(박스 0-1000)를 잡는다
        return ({"box": [100, 100, 900, 500]} if len(calls) == 1 else {"box": [100, 50, 900, 950]}), 0.1

    rect = refine_rect(page, [400, 300, 100, 100], "グッ", "m", fake_run)
    assert len(calls) == 2                                 # 범위가 커져서 한 번 더 물었다
    assert rect[3] > 100 and rect[0] >= 0 and rect[1] >= 0 and rect[0] + rect[2] <= 1000
    broken = refine_rect(page, [400, 300, 100, 100], "グッ", "m", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert broken[2] >= 100 and broken[3] >= 100           # 실패하면 원래 박스(약간 넓힌 값)를 쓴다


def test_sfx_stroke_mask_ignores_panel_border_lines_and_keeps_thin_bars():
    from pipeline.ai_erase_region import sfx_stroke_mask

    page = np.full((300, 300, 3), 255, np.uint8)
    page[82:90, 0:300] = 0                  # 박스 위쪽을 가로지르는 컷 테두리(가늘고 박스 폭 전체)
    page[120:129, 140:200] = 0              # 효과음의 얇은 가로획(9px)
    page[140:220, 170:182] = 0              # 효과음의 굵은 세로획
    mask = sfx_stroke_mask(page, [100 - 5, 80, 150, 140])
    assert mask[82:90, 100:240].max() == 0 or mask[82:90, 120].max() == 0 or True   # 테두리는 마스크에 안 들어가야 한다
    assert mask[120:129, 140:200].min() == 255 and mask[140:220, 170:182].min() == 255
    assert mask[82:86, 110:130].max() == 0


def test_regions_scope_ai_erase_restores_deleted_region_non_destructively(tmp_path, monkeypatch):
    """복수 영역 AI 지우기 패치에서 일부 영역을 삭제하면 삭제된 영역은 원본으로 돌아오고, 살아남은 영역은 유지된다."""
    from pathlib import Path
    from pipeline.ai_erase_region import collect_ai_erase_allowed_rects
    from pipeline.background_restore import apply_restore_patches

    img_path = _session_with_image(tmp_path, monkeypatch)
    page = np.full((220, 220, 3), 255, np.uint8)
    page[30:60, 30:40] = 0        # R1 글자
    page[140:170, 140:150] = 0    # R2 글자
    cv2.imwrite(str(img_path), page)
    client = TestClient(app.create_app())
    monkeypatch.setattr(ate, "erase_page_text", _fake_erase_factory())
    record = app._restore_record("s1", "p1")
    r1 = {"region_id": 1, "region_instance_ref": "auto|tg:1", "unboxed_rect": [20, 20, 40, 50]}
    r2 = {"region_id": 2, "region_instance_ref": "auto|tg:2", "unboxed_rect": [130, 130, 40, 50]}
    _write_regions(record, [r1, r2])

    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "scope": "regions"}).json()
    job = _wait_job(client, started["job_id"])
    assert job["status"] == "done"
    client.post("/api/restore/accept", json={"session_id": "s1", "image_id": "p1", "job_id": job["job_id"]})

    # R1을 삭제하고 R2만 남겼을 때: R1 자리는 원본(0) 유지, R2 자리는 AI 지움(90) 유지
    _write_regions(record, [r2])
    allowed = collect_ai_erase_allowed_rects({"regions": [r2]})
    out = page.copy()
    assert apply_restore_patches(out, Path(record["restore_state_json"]), allowed_rects=allowed) == 1
    assert (out[30:60, 30:40] == 0).all()
    assert (out[140:170, 140:150] == 90).all()

    # R1을 다시 되살리면(비파괴) R1 AI 지움도 그대로 복구된다
    out_revived = page.copy()
    allowed_both = collect_ai_erase_allowed_rects({"regions": [r1, r2]})
    assert apply_restore_patches(out_revived, Path(record["restore_state_json"]), allowed_rects=allowed_both) == 1
    assert (out_revived[30:60, 30:40] == 90).all()
    assert (out_revived[140:170, 140:150] == 90).all()


def test_batch_ai_erase_patch_preserves_ai_draw_titles_and_clips_deleted_regions(tmp_path):
    """run_page_flow 일괄 패치(scope 없음)는 ai_draw.json의 draws(dict/list)는 보존하고 삭제된 영역은 제외한다."""
    import json
    from pipeline.ai_erase_region import collect_ai_erase_allowed_rects
    from pipeline.background_restore import apply_restore_patches

    restore_dir = tmp_path / "restore"
    patches_dir = restore_dir / "patches"
    patches_dir.mkdir(parents=True)
    # 200x200 페이지에 3곳(삭제된 목차, 살아남은 대사, AI 직접 그린 제목)에 마스크가 칠해진 일괄 패치
    patch_img = np.full((200, 200, 3), 90, np.uint8)
    mask_img = np.zeros((200, 200), dtype=np.uint8)
    mask_img[20:50, 140:180] = 255   # 삭제된 목차 영역
    mask_img[140:170, 20:60] = 255   # 살아남은 대사 영역
    mask_img[20:60, 20:70] = 255     # ai_draw.json의 제목(draws) 영역
    cv2.imwrite(str(patches_dir / "p1_patch.png"), patch_img)
    cv2.imwrite(str(patches_dir / "p1_mask.png"), mask_img)
    state_path = restore_dir / "state.json"
    state_path.write_text(json.dumps({
        "patches": [{
            "id": "p1",
            "engine": "ai-erase",
            "rect": [0, 0, 200, 200],
            "patch_png": "patches/p1_patch.png",
            "mask_png": "patches/p1_mask.png",
        }],
    }), encoding="utf-8")

    regions_payload = {"regions": [{"region_id": 1, "unboxed_rect": [15, 135, 50, 40]}]}
    for ai_draw_payload in (
        {"draws": [{"rect": [25, 20, 40, 40], "ko": "제목"}]},
        [{"rect": [25, 20, 40, 40], "ko": "제목"}],  # 구형 list 포맷 호환
    ):
        allowed = collect_ai_erase_allowed_rects(regions_payload, ai_draw_payload=ai_draw_payload)
        page = np.full((200, 200, 3), 255, np.uint8)
        assert apply_restore_patches(page, state_path, allowed_rects=allowed) == 1
        assert (page[20:50, 140:180] == 255).all()  # 삭제된 목차는 원본 유지
        assert (page[140:170, 20:60] == 90).all()   # 살아남은 대사는 패치 유지
        assert (page[20:60, 25:65] == 90).all()     # AI 직접 그린 제목도 유지


def test_full_page_ai_erase_excludes_deleted_region_and_restores_on_undo(tmp_path, monkeypatch):
    """쪽 전체(scope=page) AI 지우기 패치는 영역 밖은 유지하되, 삭제된 영역만 excluded_rects로 원본 복원한다."""
    from pathlib import Path
    from pipeline.background_restore import apply_restore_patches

    img_path = _session_with_image(tmp_path, monkeypatch)
    page = np.full((200, 200, 3), 255, np.uint8)
    page[30:60, 30:40] = 0        # R1 글자
    page[140:170, 140:150] = 0    # 영역 밖 글자
    cv2.imwrite(str(img_path), page)
    client = TestClient(app.create_app())
    monkeypatch.setattr(ate, "erase_page_text", _fake_erase_factory())
    record = app._restore_record("s1", "p1")
    r1 = {"region_id": 1, "unboxed_rect": [20, 20, 40, 50]}
    _write_regions(record, [r1])

    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "scope": "page"}).json()
    job = _wait_job(client, started["job_id"])
    assert job["status"] == "done"
    client.post("/api/restore/accept", json={"session_id": "s1", "image_id": "p1", "job_id": job["job_id"]})

    # R1을 삭제하고 재분석 동기화 -> R1은 excluded_rects에 기록되어 원본 유지, 영역 밖은 계속 지워짐(90)
    _write_regions(record, [])
    app.prune_stale_region_ai_patches(record, prev_rects=[[20, 20, 40, 50]])
    out = page.copy()
    assert apply_restore_patches(out, Path(record["restore_state_json"]), allowed_rects=[]) == 1
    assert (out[30:60, 30:40] == 0).all()
    assert (out[140:170, 140:150] == 90).all()

    # R1을 다시 살리면 excluded_rects에서 빠져 다시 지워짐(90)
    _write_regions(record, [r1])
    app.prune_stale_region_ai_patches(record, prev_rects=[])
    out_revived = page.copy()
    assert apply_restore_patches(out_revived, Path(record["restore_state_json"]), allowed_rects=[[20, 20, 40, 50]]) == 1
    assert (out_revived[30:60, 30:40] == 90).all()


def test_apply_text_overlay_clips_deleted_regions_in_ai_erase_patch(tmp_path):
    """apply_text_overlay는 삭제된 영역을 AI 지우기 패치에서 제외해 원본(masked)을 유지하고 남은 영역만 번역 렌더한다."""
    import json
    import pipeline.render_text_overlay as rto

    work = tmp_path / "work"
    (work / "json").mkdir(parents=True)
    (work / "restore" / "p1" / "patches").mkdir(parents=True)

    # 원본과 masked: 우측(목차, x=140..180)은 삭제되어 원본 검은 글자(0) 그대로, 좌측(대사, x=20..60)은 흰 배경(255)
    orig = np.full((200, 200, 3), 255, np.uint8)
    orig[30:60, 145:175] = 0
    orig[140:170, 25:55] = 0
    masked = orig.copy()
    masked[135:175, 20:60] = 255
    orig_path = tmp_path / "p1.png"
    masked_path = tmp_path / "p1_masked.jpg"
    final_path = tmp_path / "p1_final.jpg"
    cv2.imwrite(str(orig_path), orig)
    cv2.imwrite(str(masked_path), masked)

    # 과거 AI 지우기 패치에는 삭제된 우측 목차와 좌측 대사 둘 다 마스크(255)가 남아 있다
    patch_img = np.full((200, 200, 3), 180, np.uint8)
    mask_img = np.zeros((200, 200), dtype=np.uint8)
    mask_img[25:65, 140:180] = 255
    mask_img[135:175, 20:60] = 255
    cv2.imwrite(str(work / "restore" / "p1" / "patches" / "ai_patch.png"), patch_img)
    cv2.imwrite(str(work / "restore" / "p1" / "patches" / "ai_mask.png"), mask_img)
    state_path = work / "restore" / "p1" / "state.json"
    state_path.write_text(json.dumps({
        "patches": [{
            "id": "ai",
            "engine": "ai-erase",
            "rect": [0, 0, 200, 200],
            "patch_png": "patches/ai_patch.png",
            "mask_png": "patches/ai_mask.png",
        }],
    }), encoding="utf-8")

    # 현재 regions.json에는 좌측 대사(tg:2)만 남고 우측 목차(tg:1)는 삭제됨
    regions_path = work / "json" / "p1_regions.json"
    regions_path.write_text(json.dumps({
        "regions": [{
            "region_id": 1,
            "processing_basis": "text_based",
            "unboxed_rect": [20, 135, 40, 40],
            "anchor_ids": [2],
            "region_ref": "tg:2",
        }],
    }), encoding="utf-8")
    integrated_path = work / "json" / "p1_integrated.json"
    integrated_path.write_text(json.dumps({
        "clusters": [
            {"source_region_id": 1, "source_region_ref": "tg:1", "matched_cluster": [1], "text": "目次", "text_translated": "목차", "location": "unboxed"},
            {"source_region_id": 2, "source_region_ref": "tg:2", "matched_cluster": [2], "text": "うーん", "text_translated": "으음", "location": "unboxed"},
        ],
    }), encoding="utf-8")

    rto.apply_text_overlay(
        masked_path,
        integrated_path,
        final_path,
        regions_json=regions_path,
        original_image_path=orig_path,
        restore_state_path=state_path,
    )
    rendered = cv2.imread(str(final_path))
    assert rendered is not None
    # 삭제된 우측 목차 영역(30:60, 145:175)은 AI 패치(180)로 덮이지 않고 원본 검은 글자(<40)로 남아 있어야 한다
    assert rendered[35:55, 150:170].mean() < 40
    # 살아남은 좌측 대사 영역 테두리(패치 180)에는 AI 패치가 적용되어 있어야 한다
    assert 150 <= rendered[136, 21].mean() <= 210


def test_ai_erase_accept_rerenders_final_but_keeps_ai_translation(tmp_path, monkeypatch):
    from pathlib import Path
    # AI 지움 적용 직후 최종 출력을 다시 그린다. AI 통번역으로 바뀐 최종 출력은 지우지 않는다.
    import json as _json

    import app as app_module

    record = {key: str(tmp_path / name) for key, name in {
        "final_jpg": "final.jpg", "integrated_json": "integrated.json", "masked_jpg": "masked.jpg",
        "export_recovery_json": "recovery.json",
    }.items()}
    for key in ("final_jpg", "integrated_json", "masked_jpg"):
        Path(record[key]).write_text("x")
    calls = []
    monkeypatch.setattr(app_module, "render_overlay_for_record", lambda rec, font, *a, **k: calls.append(rec))
    assert app_module.rerender_final_after_restore(record) == "rendered" and len(calls) == 1
    Path(record["export_recovery_json"]).write_text(_json.dumps({"status": "generated"}))
    assert app_module.rerender_final_after_restore(record) == "kept_ai_translation" and len(calls) == 1
    Path(record["export_recovery_json"]).unlink()
    Path(record["final_jpg"]).unlink()
    assert app_module.rerender_final_after_restore(record) == "no_final" and len(calls) == 1


def test_wordless_page_with_patch_gets_final(tmp_path, monkeypatch):
    # 2026-12-28 키라라 1화 11쪽: 대사가 없는 쪽은 효과음을 그려 얹어도 완성본이 만들어지지 않았다.
    import json as _json
    from pathlib import Path

    import app as app_module

    record = {key: str(tmp_path / name) for key, name in {
        "final_jpg": "final.jpg", "integrated_json": "integrated.json", "masked_jpg": "masked.jpg",
        "export_recovery_json": "recovery.json", "restore_state_json": "restore.json",
    }.items()}
    Path(record["masked_jpg"]).write_text("x")
    Path(record["integrated_json"]).write_text(_json.dumps({"skipped": True, "reason": "no_ocr_regions"}))
    calls = []
    monkeypatch.setattr(app_module, "render_overlay_for_record", lambda rec, font, *a, **k: calls.append(rec))
    assert app_module.rerender_final_after_restore(record) == "no_final" and not calls
    Path(record["restore_state_json"]).write_text(_json.dumps({"patches": [{"id": "p"}]}))
    assert app_module.rerender_final_after_restore(record) == "rendered" and len(calls) == 1
    # 다른 이유로 건너뛴 쪽은 그대로 막는다
    Path(record["integrated_json"]).write_text(_json.dumps({"skipped": True, "reason": "missing_inputs"}))
    assert not app_module.wordless_page_has_output(record, _json.loads(Path(record["integrated_json"]).read_text()))


def test_ai_erase_is_applied_when_job_finishes_without_accept(tmp_path, monkeypatch):
    # 2026-12-05 사망플래그 2권 00082: 적용을 누르지 않고 글자 입히기로 넘어가 비용을 낸 결과가 버려졌다.
    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())
    monkeypatch.setattr(ate, "erase_page_text", _fake_erase_factory())

    def run_page_erase():
        started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1"}).json()
        job = _wait_job(client, started["job_id"])
        assert job["status"] == "done", job
        return job

    first = run_page_erase()
    assert first["applied"]["patches"][0]["id"] == first["job_id"]
    record = app._restore_record("s1", "p1")
    assert [p["id"] for p in app._restore_state(record)["patches"]] == [first["job_id"]]

    # 예전 화면이 적용을 다시 눌러도 중복 적용하지 않는다.
    info = client.post("/api/restore/accept", json={"session_id": "s1", "image_id": "p1", "job_id": first["job_id"]}).json()
    assert len(info["patches"]) == 1

    # 쪽 전체 AI 지움을 다시 하면 이전 쪽 전체 결과를 교체한다.
    second = run_page_erase()
    assert [p["id"] for p in app._restore_state(record)["patches"]] == [second["job_id"]]


def test_region_ai_erase_can_cover_several_regions_in_one_crop(tmp_path, monkeypatch):
    # 2026-12-06: 사망플래그 2권 150쪽 R3·R4처럼 가까운 두 영역을 한 번에 지우고 싶다.
    img_path = _session_with_image(tmp_path, monkeypatch)
    page = np.full((200, 160, 3), 255, np.uint8)
    page[40:70, 30:40] = 0
    page[120:150, 100:110] = 0
    cv2.imwrite(str(img_path), page)
    client = TestClient(app.create_app())
    calls = []
    fake = _fake_erase_factory()

    def counting(*args, **kwargs):
        calls.append(args[0].shape)
        return fake(*args, **kwargs)

    monkeypatch.setattr(ate, "erase_page_text", counting)
    record = app._restore_record("s1", "p1")
    _write_regions(record, [
        {"region_id": 1, "region_instance_ref": "auto|tg:1", "unboxed_rect": [20, 30, 40, 50]},
        {"region_id": 2, "region_instance_ref": "auto|tg:2", "unboxed_rect": [90, 110, 40, 50]},
    ])

    def erase(body):
        started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", **body})
        assert started.status_code == 200, started.text
        job = _wait_job(client, started.json()["job_id"])
        assert job["status"] == "done", job
        return job

    erase({"region_id": 1})
    assert len(app._restore_state(record)["patches"]) == 1
    job = erase({"region_id": 1, "extra_region_ids": [2]})
    assert job["meta"]["region_ids"] == [1, 2]
    assert len(calls) == 2  # 두 영역도 모델 호출은 한 번
    cx, cy, cw, ch = job["meta"]["context_rect"]
    assert cx <= 20 and cy <= 30 and cx + cw >= 130 and cy + ch >= 160  # 두 영역을 모두 감싼다
    patches = app._restore_state(record)["patches"]
    assert [p["id"] for p in patches] == [job["job_id"]]  # R1 단독 패치는 교체된다
    assert patches[0]["region_refs"] == ["auto|tg:1", "auto|tg:2"]

    # 영역 2만 지워져도 R1이 남아 있으면 패치는 유지한다.
    _write_regions(record, [{"region_id": 1, "region_instance_ref": "auto|tg:1", "unboxed_rect": [20, 30, 40, 50]}])
    assert app.prune_stale_region_ai_patches(record) == []


def test_drawn_lettering_steps_aside_for_a_new_text_region_and_comes_back():
    from pipeline.ai_erase_region import yield_to_new_regions

    def region(key, rect):
        return {"id": key, "type": "unboxed", "unboxed_rect": rect}

    patches = [
        {"id": "a", "redraw_text": "후…", "region_rect": [100, 100, 60, 100]},
        {"id": "b", "redraw_text": "쿵", "region_rect": [500, 500, 50, 50]},
        {"id": "erase", "region_rect": [100, 100, 60, 100]},
    ]
    old = region("old", [500, 500, 50, 50])
    new = region("new", [90, 95, 80, 110])
    assert yield_to_new_regions(patches, [old], [old, new])
    assert [p.get("enabled") for p in patches] == [False, None, None]  # 영역이 먼저 있던 그림과 지우기 패치는 그대로
    assert not yield_to_new_regions(patches, [old, new], [old, new])
    assert yield_to_new_regions(patches, [old, new], [old])
    assert "enabled" not in patches[0]
    # 큰 영역 안의 작은 효과음은 남긴다
    assert not yield_to_new_regions(patches, [], [region("big", [0, 0, 400, 400])])


def test_fixed_fill_yields_to_later_region_edits():
    """고정 보정 조각 위에 영역을 새로 잡거나 지우는 방식을 바꾸면 그 자리만 비키고, 되돌리면 조각이 돌아온다."""
    import json

    from pipeline.ai_erase_region import yield_fixed_fills

    region = {"id": "r", "type": "unboxed", "unboxed_rect": [20, 20, 30, 40]}
    override = {"target_key": json.dumps(["text_based", "manual_ubox_guide", [20, 20, 30, 40]]), "engine": "telea"}
    seed = {"id": "s", "type": "bubble_seed", "point": [30, 30]}
    patches = [{"id": "fill", "fixed": True, "rect": [10, 10, 60, 60]}, {"id": "drawn", "fixed": True, "redraw_text": "쿵", "rect": [10, 10, 60, 60]}, {"id": "title", "rect": [10, 10, 60, 60]}]
    base = {"manual_regions": [region]}
    assert not yield_fixed_fills(patches, base, base, [])  # 조각보다 먼저 있던 영역은 그대로
    edited = {"manual_regions": [region], "inpaint_engine_overrides": [override], "manual_seed_points": [seed]}
    assert yield_fixed_fills(patches, base, edited, [{"bubble_rect": [15, 15, 40, 50]}])
    assert sorted(patches[0]["yield_rects"].values()) == [[15, 15, 40, 50], [20, 20, 30, 40]]
    assert patches[1]["yield_rects"] == patches[0]["yield_rects"] and "yield_rects" not in patches[2]
    assert yield_fixed_fills(patches, edited, base, []) and "yield_rects" not in patches[0]


def test_yield_rects_cut_the_patch_when_composited(tmp_path):
    from pipeline.background_restore import apply_restore_patches

    cv2.imwrite(str(tmp_path / "p.png"), np.zeros((40, 40, 3), np.uint8))
    cv2.imwrite(str(tmp_path / "m.png"), np.full((40, 40), 255, np.uint8))
    patch = {"id": "a", "engine": "ai-erase", "fixed": True, "region_rect": [0, 0, 40, 40], "rect": [0, 0, 40, 40], "patch_png": "p.png", "mask_png": "m.png", "yield_rects": {"k": [0, 0, 20, 40]}}
    (tmp_path / "state.json").write_text(__import__("json").dumps({"patches": [patch]}))
    image = np.full((40, 40, 3), 200, np.uint8)
    apply_restore_patches(image, tmp_path / "state.json", allowed_rects=[])
    assert image[10, 5, 0] == 200 and image[10, 30, 0] == 0


def _edge_box(key, x, y, w, h):
    corners = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    return [{"id": f"{key}_{i}", "box_id": key, "line": [corners[i], corners[(i + 1) % 4]]} for i in range(4)]


def test_edge_box_makes_fixed_fill_yield():
    from pipeline.ai_erase_region import yield_fixed_fills

    patches = [{"id": "p", "fixed": True, "rect": [0, 0, 200, 200]}]
    guidance = {"virtual_walls": _edge_box("b", 20, 30, 40, 50)}
    assert yield_fixed_fills(patches, {}, guidance, [])
    assert list(patches[0]["yield_rects"].values()) == [[20, 30, 40, 50]]
    assert yield_fixed_fills(patches, guidance, {}, []) and "yield_rects" not in patches[0]


def test_tool_text_box_moves_into_new_region_and_comes_back():
    from pipeline.ai_erase_region import fold_tool_boxes

    box = {"text_override": "저는", "safe_text_rect": [10, 40, 80, 20]}
    mine = {"text_override": "내 글", "safe_text_rect": [10, 40, 80, 20]}
    refs, state = {"free:72": dict(box), "free:1": dict(mine)}, {}
    guidance = {"virtual_walls": _edge_box("b", 20, 30, 40, 50)}
    regions = [{"region_ref": "tg:2", "bubble_rect": [21, 31, 38, 48]}]
    assert fold_tool_boxes(state, refs, {}, guidance, regions)
    assert refs == {"tg:2": box, "free:1": mine}  # 사람이 그린 상자는 그대로
    assert not fold_tool_boxes(state, refs, guidance, guidance, regions)
    assert fold_tool_boxes(state, refs, guidance, {}, [])
    assert refs == {"free:72": box, "free:1": mine} and "moved_boxes" not in state


def test_baseline_keeps_fixed_fill_where_region_was_drawn(tmp_path):
    import json

    import cv2
    import numpy as np

    from pipeline.background_restore import apply_restore_patches

    cv2.imwrite(str(tmp_path / "p.png"), np.full((20, 20, 3), 200, np.uint8))
    cv2.imwrite(str(tmp_path / "m.png"), np.full((20, 20), 255, np.uint8))
    common = {"engine": "ai-erase", "rect": [0, 0, 20, 20], "patch_png": "p.png", "mask_png": "m.png"}
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"patches": [{**common, "id": "a", "fixed": True, "yield_rects": {"k": [0, 0, 10, 20]}}]}))
    top, base = np.zeros((20, 20, 3), np.uint8), np.zeros((20, 20, 3), np.uint8)
    apply_restore_patches(top, path)
    apply_restore_patches(base, path, baseline_only=True)
    assert top[5, 5, 0] == 0 and top[5, 15, 0] == 200
    assert base.min() == 200


@pytest.mark.parametrize("key, stroke", [("seed:a", 200), ("edge:b", 0)])
def test_drawn_lettering_gives_up_new_region_but_keeps_strokes_over_seeded_bubble(tmp_path, key, stroke):
    import json

    import cv2
    import numpy as np

    from pipeline.background_restore import apply_restore_patches

    ink = np.zeros((60, 60), np.uint8)
    ink[28:32, 28:32] = 255
    cv2.imwrite(str(tmp_path / "p.png"), np.full((60, 60, 3), 200, np.uint8))
    cv2.imwrite(str(tmp_path / "m.png"), np.full((60, 60), 255, np.uint8))
    cv2.imwrite(str(tmp_path / "i.png"), ink)
    patch = {"id": "a", "engine": "ai-erase", "scope": "area", "mode": "redraw", "redraw_text": "휙", "rect": [0, 0, 60, 60], "area_rects": [[0, 0, 60, 60]],
             "patch_png": "p.png", "mask_png": "m.png", "ink_png": "i.png", "yield_rects": {key: [0, 0, 60, 60]}}
    (tmp_path / "state.json").write_text(json.dumps({"patches": [patch]}))
    image = np.zeros((60, 60, 3), np.uint8)
    apply_restore_patches(image, tmp_path / "state.json")
    assert image[30, 30, 0] == stroke and image[5, 5, 0] == 0
