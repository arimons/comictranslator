"""AI 통번역 이미지에서 지정한 곳만 다시 그려 최종 출력에 얹는 흐름."""
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

import app
from tests.test_ai_erase_redraw import _setup
from tests.test_ai_text_erase import _write_regions
from tests.test_background_restore import _wait_job

BODY = {"session_id": "s1", "image_id": "p1", "mode": "redraw", "target": "final"}


def _translated(tmp_path, monkeypatch):
    """원본은 흰색(255), 통번역 이미지는 무늬가 있는 그림. 가짜 모델은 받은 그림을 90으로 칠해 돌려준다."""
    client, record, calls = _setup(tmp_path, monkeypatch)
    final = Path(record["final_jpg"])
    final.parent.mkdir(parents=True, exist_ok=True)
    art = np.random.default_rng(1).integers(120, 220, (25, 20, 3), dtype=np.uint8)
    Image.fromarray(cv2.resize(art, (160, 200), interpolation=cv2.INTER_CUBIC)).save(final, "JPEG", quality=92)
    _mark_generated(record)
    return client, record, calls, final


def _mark_generated(record):
    path = Path(record["export_recovery_json"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "generated"}), encoding="utf-8")


def _redraw(client, *areas):
    started = client.post("/api/restore/ai-erase", json={**BODY, "areas": [{"rect": rect, "korean": korean} for rect, korean in areas]})
    assert started.status_code == 200, started.text
    return _wait_job(client, started.json()["job_id"])


def _undo(client, patch_id):
    res = client.post("/api/restore/patch/remove", json={"session_id": "s1", "image_id": "p1", "patch_id": patch_id})
    assert res.status_code == 200, res.text
    return res.json()


def _final_patches(client):
    return client.get("/api/restore/info?session_id=s1&image_id=p1").json()["final_patches"]


def test_only_the_marked_rect_of_the_translated_image_changes_and_undo_restores_the_file(tmp_path, monkeypatch):
    client, record, calls, final = _translated(tmp_path, monkeypatch)
    before_raw, before = final.read_bytes(), cv2.imread(str(final)).astype(int)

    job = _redraw(client, ([48, 64, 32, 40], "고오"))
    assert job["status"] == "done", job
    assert job["applied"]["final_rerender"] == "final_edited" and job["meta"]["target"] == "final"
    assert '"고오"' in calls[0]["prompt"] and "already been translated" in calls[0]["prompt"]
    sent = cv2.imread(str(Path(record["restore_dir"]) / "jobs" / job["job_id"] / "crop_before.webp"))
    assert abs(sent.astype(int) - before).max() <= 3  # 원본(흰색)이 아니라 통번역 이미지를 보냈다

    after = cv2.imread(str(final)).astype(int)
    assert abs(after[70:98, 54:74] - 90).max() <= 6
    outside = np.ones((200, 160), bool)
    outside[48:112, 32:96] = False  # JPEG 16px 블록 단위로 사각형 둘레까지만 영향이 있다
    diff = abs(after - before)[outside]  # 같은 압축값으로 다시 저장한 반올림 오차뿐이다
    assert diff.max() <= 8 and diff.mean() < 1
    assert app._restore_state(record).get("patches", []) == []  # 마스크 쪽은 건드리지 않는다

    assert _undo(client, job["job_id"])["final_patches"] == []
    assert final.read_bytes() == before_raw


def test_edits_stack_replace_the_same_spot_and_undo_one_by_one(tmp_path, monkeypatch):
    client, record, _calls, final = _translated(tmp_path, monkeypatch)
    raw = final.read_bytes()
    _redraw(client, ([10, 10, 30, 30], "쿵"), ([100, 150, 30, 30], "쾅"))
    again = _redraw(client, ([12, 12, 30, 30], "쿠웅"))
    assert sorted(p["redraw_text"] for p in _final_patches(client)) == ["쾅", "쿠웅"]
    # 같은 자리를 다시 그릴 때는 전에 그린 조각이 아니라 통번역 이미지를 보낸다
    sent = cv2.imread(str(Path(record["restore_dir"]) / "jobs" / again["job_id"] / "crop_before.webp"))
    assert sent[14:36, 14:36].min() > 100 and abs(sent[155:175, 105:125].astype(int) - 90).max() <= 2
    for patch in _final_patches(client):
        _undo(client, patch["id"])
    assert final.read_bytes() == raw


def test_new_translation_drops_old_edits_and_late_result_is_not_applied(tmp_path, monkeypatch):
    client, record, _calls, final = _translated(tmp_path, monkeypatch)
    _redraw(client, ([10, 10, 30, 30], "쿵"))
    Image.new("RGB", (160, 200), (200, 200, 200)).save(final, "JPEG")
    fresh = final.read_bytes()
    assert _final_patches(client) == []

    from pipeline import ai_text_erase as ate
    fake = ate.erase_page_text

    def replaced_meanwhile(image, *args, **kwargs):
        Image.new("RGB", (160, 200), (30, 30, 30)).save(final, "JPEG")
        return fake(image, *args, **kwargs)

    assert final.read_bytes() == fresh
    monkeypatch.setattr(ate, "erase_page_text", replaced_meanwhile)
    job = _redraw(client, ([10, 10, 30, 30], "쿵"))
    assert job["status"] == "error" and "바뀌어" in job["error"]
    assert cv2.imread(str(final)).max() < 40


def test_brushed_bubble_is_kept_but_a_marked_bubble_is_redrawn(tmp_path, monkeypatch):
    client, record, _calls, final = _translated(tmp_path, monkeypatch)
    _write_regions(record, [{"region_id": 2, "region_instance_ref": "auto|tg:2", "type": "bubble", "bubble_rect": [80, 20, 60, 60],
                             "polygon": [[80, 20], [140, 20], [140, 80], [80, 80]]}])
    before = cv2.imread(str(final)).astype(int)
    job = _redraw(client, ([16, 20, 80, 50], "콰앙"))
    after = cv2.imread(str(final)).astype(int)
    assert abs(after[24:64, 98:136] - before[24:64, 98:136]).max() <= 8
    assert abs(after[24:64, 84:94] - before[24:64, 84:94]).mean() < 5 and abs(after[26:64, 20:70] - 90).max() <= 6
    _undo(client, job["job_id"])
    _redraw(client, ([90, 30, 40, 40], "뭐야"))
    assert abs(cv2.imread(str(final)).astype(int)[36:64, 96:124] - 90).max() <= 6


def test_final_target_needs_a_translated_page_and_areas(tmp_path, monkeypatch):
    client, record, calls, _final = _translated(tmp_path, monkeypatch)
    areas = [{"rect": [10, 10, 30, 30], "korean": "쿵"}]
    assert client.post("/api/restore/ai-erase/estimate", json={**BODY, "areas": areas}).status_code == 200
    assert client.post("/api/restore/ai-erase", json={**BODY, "region_id": 1}).status_code == 400
    Path(record["export_recovery_json"]).unlink()
    for path in ("/api/restore/ai-erase", "/api/restore/ai-erase/estimate"):
        assert client.post(path, json={**BODY, "areas": areas}).status_code == 409
    assert calls == []
