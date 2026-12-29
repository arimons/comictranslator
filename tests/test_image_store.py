"""중간 이미지의 무손실 저장, 예전 PNG 읽기, 작업 완료, 기존 프로젝트 변환."""
from __future__ import annotations

import base64
import io
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

import app
from pipeline import gemini_image as gi
from pipeline import image_store as store
from pipeline.page_crop import crop_page_artifacts, split_page_artifacts
from pipeline.project_finish import plan_finish
from scripts import migrate_images_to_webp as convert
from tests.test_ai_erase_redraw import _setup
from tests.test_background_restore import _wait_job
from tests.test_gemini_image import FakeInteractions, _client

KEY = {"session_id": "s1", "image_id": "p1"}


def _noise(height, width, channels=3, seed=0):
    return np.random.default_rng(seed).integers(0, 256, (height, width, channels), dtype=np.uint8)


def _art(height, width, seed=0):
    """PNG보다 WebP가 작아지는, 그림에 가까운 무늬."""
    small = np.random.default_rng(seed).integers(0, 256, (height // 8, width // 8, 3), dtype=np.uint8)
    return cv2.resize(small, (width, height), interpolation=cv2.INTER_CUBIC)


# ── 저장과 읽기 ──────────────────────────────────────────────


@pytest.mark.parametrize("fast", [True, False])
def test_saved_image_reads_back_the_same_pixels(tmp_path, fast):
    image = _noise(57, 83)
    path = store.save_image(tmp_path / "crop_after", image, fast=fast)
    assert path.suffix == ".webp" and np.array_equal(cv2.imread(str(path)), image)


def test_color_under_transparent_pixels_survives(tmp_path):
    image = _noise(40, 50, 4)
    image[:20, :, 3] = 0
    path = store.save_image(tmp_path / "layer", image)
    assert np.array_equal(cv2.imread(str(path), cv2.IMREAD_UNCHANGED), image)


def test_image_webp_cannot_hold_stays_png(tmp_path):
    wide = np.zeros((4, store.WEBP_MAX_SIDE + 1, 3), np.uint8)
    deep = np.arange(200, dtype=np.uint16).reshape(10, 20) * 300
    for name, image in (("wide", wide), ("deep", deep)):
        path = store.save_image(tmp_path / name, image)
        assert path.suffix == ".png" and np.array_equal(cv2.imread(str(path), cv2.IMREAD_UNCHANGED), image)


def test_old_name_opens_the_new_file_and_new_save_replaces_the_old_format(tmp_path):
    cv2.imwrite(str(tmp_path / "a_patch.png"), _noise(8, 8))
    assert store.image_file(tmp_path / "a_patch").name == "a_patch.png"
    store.save_image(tmp_path / "a_patch", _noise(8, 8, seed=1))
    assert [path.name for path in tmp_path.iterdir()] == ["a_patch.webp"]
    assert store.image_file(tmp_path / "a_patch.png").name == "a_patch.webp"


def test_linked_copy_survives_delete_and_rewrite_of_the_other(tmp_path):
    image = _noise(16, 16)
    source = store.save_image(tmp_path / "jobs/crop_after", image)
    patch = store.link_image(source, tmp_path / "patches/x_patch")
    assert patch.samefile(source)
    assert store.link_image(source, tmp_path / "patches/x_patch") == patch  # 같은 파일로 다시 이어도 임시 파일이 남지 않는다
    assert [path.name for path in patch.parent.iterdir()] == ["x_patch.webp"]
    store.save_image(source, _noise(16, 16, seed=1))
    assert np.array_equal(cv2.imread(str(patch)), image)
    source.unlink()
    assert np.array_equal(cv2.imread(str(patch)), image)


def test_gemini_still_receives_png_while_disk_copy_is_webp(tmp_path):
    fake, sent = FakeInteractions(), []
    reply = fake.create
    fake.create = lambda **kwargs: sent.append(kwargs["input"][1]) or reply(**kwargs)
    gi.edit_image(_noise(1080, 960), "erase", tmp_path, quality="low", client=_client(fake))
    raw = base64.b64decode(sent[0]["data"])
    kept = store.find_image(tmp_path / "gemini_image_request")
    assert sent[0]["mime_type"] == "image/png" and raw.startswith(b"\x89PNG") and kept.suffix == ".webp"
    assert np.array_equal(cv2.imread(str(kept)), cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR))


# ── 쪽 자르기 ────────────────────────────────────────────────


@pytest.mark.parametrize("suffix", [".webp", ".png"])
def test_crop_and_split_keep_format_and_pixels(tmp_path, suffix):
    page, patch = _noise(200, 300), _noise(100, 200, seed=1)
    base = tmp_path / "book"
    source = base / "input/p1.png"
    restore = base / "work/restore/p1"
    (restore / "patches").mkdir(parents=True)
    source.parent.mkdir(parents=True)
    cv2.imwrite(str(source), page)
    Image.fromarray(page[..., ::-1]).save(restore / f"preview{suffix}", **({"lossless": True} if suffix == ".webp" else {}))
    Image.fromarray(patch[..., ::-1]).save(restore / f"patches/x_patch{suffix}", **({"lossless": True} if suffix == ".webp" else {}))
    cv2.imwrite(str(restore / "patches/x_mask.png"), np.full((100, 200), 255, np.uint8))
    # 상태에는 변환 전 이름이 적혀 있다
    (restore / "state.json").write_text(json.dumps({"patches": [
        {"id": "x", "rect": [50, 50, 200, 100], "patch_png": "patches/x_patch.png", "mask_png": "patches/x_mask.png"}]}))
    split_page_artifacts(session_base=base, input_path=source, stem="p1", split_x=150, crop_rect=None, preserve_work=True,
                         crop_cv_fn=lambda rows, rect, size: rows)
    left = base / "work/restore/p1_p02_L"
    named = json.loads((left / "state.json").read_text())["patches"][0]["patch_png"]
    assert named == f"patches/x_patch{suffix}"
    assert np.array_equal(cv2.imread(str(left / named)), patch[:, :100])
    crop_page_artifacts(session_base=base, input_path=source, stem="p1", crop_rect=[100, 0, 200, 200],
                        crop_cv_fn=lambda rows, rect, size: rows)
    for path, expected in ((restore / f"preview{suffix}", page[:, 100:]), (restore / f"patches/x_patch{suffix}", patch[:, 50:])):
        with Image.open(path) as image:
            assert image.format == suffix[1:].upper()
        assert np.array_equal(cv2.imread(str(path)), expected)


# ── 작업 완료 ────────────────────────────────────────────────


def _erased(tmp_path, monkeypatch):
    """쪽 전체를 AI로 지워 패치·jobs 이미지·미리보기가 있는 프로젝트."""
    client, record, _calls = _setup(tmp_path, monkeypatch)
    masked = Path(record["masked_jpg"])
    masked.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(masked), np.full((200, 160, 3), 200, np.uint8))
    job = _wait_job(client, client.post("/api/restore/ai-erase", json=KEY).json()["job_id"])
    assert job["status"] == "done", job
    restore = Path(record["restore_dir"])
    return client, restore, restore / "jobs" / job["job_id"], job


def _page(client):
    return client.get("/api/session/s1/page/p1").json()["image"]


def test_result_is_stored_once(tmp_path, monkeypatch):
    _client_, restore, job_dir, job = _erased(tmp_path, monkeypatch)
    patch = json.loads((restore / "state.json").read_text())["patches"][0]
    assert patch["patch_png"] == f"patches/{job['job_id']}_patch.webp" and patch["mask_png"].endswith("_mask.png")
    assert (restore / patch["patch_png"]).samefile(job_dir / "crop_after.webp")


def test_finish_removes_only_rebuildable_images_and_editing_still_works(tmp_path, monkeypatch):
    client, restore, job_dir, _job = _erased(tmp_path, monkeypatch)
    preview = cv2.imread(str(restore / "preview.webp"))
    before = {path for path in (tmp_path / "sessions").rglob("*") if path.is_file()}
    plan = client.get("/api/session/s1/finish").json()
    # crop_after는 조각과 같은 파일이라 지워도 용량이 줄지 않는다
    assert plan["files"] == 3
    assert plan["bytes"] == sum((folder / name).stat().st_size for folder, name in ((job_dir, "crop_before.webp"), (restore, "preview.webp")))
    assert before == {path for path in (tmp_path / "sessions").rglob("*") if path.is_file()}  # 보기만 했다

    assert client.post("/api/session/s1/finish").json()["bytes"] == plan["bytes"]
    gone = before - {path for path in (tmp_path / "sessions").rglob("*") if path.is_file()}
    assert {path.name for path in gone} == {"crop_before.webp", "crop_after.webp", "preview.webp"}

    # 다시 열면 미리보기가 같은 그림으로 만들어지고, 되돌리기와 다시 지우기가 된다
    url = _page(client)["restore_preview_url"]
    assert url.startswith("/api/restore/preview?")
    response = client.get(url)
    assert response.status_code == 200
    assert np.array_equal(cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR), preview)
    info = client.get("/api/restore/info", params=KEY).json()
    assert client.get(info["patches"][0]["patch_url"]).status_code == 200
    assert client.post("/api/restore/patch/remove", json={**KEY, "patch_id": info["patches"][0]["id"]}).json()["patches"] == []
    assert _page(client)["restore_preview_url"] is None
    again = _wait_job(client, client.post("/api/restore/ai-erase", json=KEY).json()["job_id"])
    assert len(again["applied"]["patches"]) == 1


def test_finish_keeps_results_that_exist_nowhere_else(tmp_path, monkeypatch):
    _client_, restore, job_dir, _job = _erased(tmp_path, monkeypatch)
    base = app.session_dir("s1")
    failed = restore / "jobs/failed"
    store.save_image(failed / "crop_after", _noise(20, 20))
    store.save_image(failed / "crop_before", _noise(20, 20, seed=1))
    state_path = restore / "state.json"
    state = json.loads(state_path.read_text())
    state["patches"].append({"id": "direct", "patch_png": "jobs/direct/crop_before.webp", "mask_png": "patches/none.png"})
    state_path.write_text(json.dumps(state))
    direct = store.save_image(restore / "jobs/direct/crop_before", _noise(20, 20))
    (base / "work/json").mkdir(parents=True, exist_ok=True)
    (base / "work/json/p1_sfx.json").write_text(json.dumps({"draw_job": job_dir.name}))
    plan = plan_finish(base)
    assert failed / "crop_before.webp" in plan.remove
    assert not {failed / "crop_after.webp", direct, job_dir / "crop_before.webp", job_dir / "crop_after.webp"} & set(plan.remove)
    assert restore / "preview.webp" not in plan.remove  # 가리키는 파일이 하나 없어 똑같이 다시 만들 수 없다
    store.save_image(job_dir / "crop_model", _noise(20, 20))  # 모델 원본이 따로 있으면 합성용 crop_after는 지운다
    assert job_dir / "crop_after.webp" in plan_finish(base).remove
    assert plan.kept == {"only_result": 1, "in_use": 1, "recompose_source": 2, "preview_not_rebuildable": 1}


def test_finish_is_refused_while_a_job_runs(tmp_path, monkeypatch):
    client, restore, _job_dir, _job = _erased(tmp_path, monkeypatch)
    monkeypatch.setitem(app._RESTORE_JOBS, "busy", {"job_id": "busy", "session_id": "s1", "status": "running"})
    assert client.get("/api/session/s1/running").json()["restore_jobs"] == 1
    assert client.post("/api/session/s1/finish").status_code == 409
    assert (restore / "preview.webp").exists()


def test_loading_project_counts_as_busy(tmp_path, monkeypatch):
    client, restore, _job_dir, _job = _erased(tmp_path, monkeypatch)
    assert client.get("/api/session/s1/running").json()["hydrating"] is False
    monkeypatch.setattr(app, "_LOAD_HYDRATE_RUNNING", {("s1", "p1")})
    assert client.get("/api/session/s1/running").json()["hydrating"] is True
    assert client.post("/api/session/s1/finish").status_code == 409
    assert (restore / "preview.webp").exists()


@pytest.mark.parametrize("field, value", [("pages", {"p1": "ocr"}), ("restore_jobs", 1), ("hydrating", True)])
def test_migration_skips_a_project_the_app_is_working_on(monkeypatch, field, value):
    state = {"pages": {}, "restore_jobs": 0, "hydrating": False}
    monkeypatch.setattr(convert.urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(json.dumps(state).encode()))
    assert convert.busy_reason("http://test", "s1") == ""
    state[field] = value
    assert convert.busy_reason("http://test", "s1") == "앱이 처리 중"
    del state["hydrating"]
    assert "예전 코드" in convert.busy_reason("http://test", "s1")


def test_include_recent_still_skips_a_busy_project(tmp_path, monkeypatch):
    (tmp_path / "p1").mkdir()
    (tmp_path / "p1/project.json").write_text("{}")
    assert convert.select(tmp_path, [], "")[0] == []
    assert convert.select(tmp_path, [], "", True)[0] == [tmp_path / "p1"]
    monkeypatch.setattr(convert, "busy_reason", lambda *_a: "앱이 처리 중")
    assert convert.select(tmp_path, [], "http://test", True)[0] == []


def test_preview_removed_by_finish_is_rebuilt_for_a_page_without_text(tmp_path, monkeypatch):
    from scripts.series_batch import ensure_final

    client, restore, _job_dir, _job = _erased(tmp_path, monkeypatch)
    client.post("/api/session/s1/finish")
    ensure_final("s1", "p1")
    final = cv2.imread(app._restore_record("s1", "p1")["final_jpg"])
    assert abs(final.astype(int) - 90).max() <= 2


# ── 기존 프로젝트 변환 ───────────────────────────────────────


OLD_JOB = "120000_ai-erase_old"


def _old_project(tmp_path, monkeypatch):
    """예전 코드가 남긴 PNG 프로젝트. 조각과 crop_after는 내용이 같은 별개 파일이다."""
    client, record, _calls = _setup(tmp_path, monkeypatch)
    page, result = _art(200, 160), _art(200, 160, seed=1)
    cv2.imwrite(record["input_path"], page)
    restore = Path(record["restore_dir"])
    job_dir = restore / "jobs" / OLD_JOB
    for folder in (job_dir, restore / "patches", Path(record["masked_jpg"]).parent):
        folder.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(record["masked_jpg"], page)
    cv2.imwrite(str(job_dir / "crop_before.png"), page)
    for path in (job_dir / "crop_after.png", restore / "patches" / f"{OLD_JOB}_patch.png"):
        cv2.imwrite(str(path), result)
    mask = np.zeros((200, 160), np.uint8)
    mask[50:150, 40:120] = 255
    for path in (job_dir / "crop_mask.png", restore / "patches" / f"{OLD_JOB}_mask.png"):
        cv2.imwrite(str(path), mask)
    (restore / "state.json").write_text(json.dumps({"patches": [{
        "id": OLD_JOB, "engine": "ai-erase", "scope": "page", "rect": [0, 0, 160, 200],
        "patch_png": f"patches/{OLD_JOB}_patch.png", "mask_png": f"patches/{OLD_JOB}_mask.png"}]}))
    preview = cv2.imread(record["masked_jpg"])
    preview[mask > 0] = result[mask > 0]
    cv2.imwrite(str(restore / "preview.png"), preview)
    old = 1_700_000_000
    for path in app.session_dir("s1").rglob("*"):
        os.utime(path, (old, old))
    return client, restore, job_dir


def _open(client):
    image = _page(client)
    info = client.get("/api/restore/info", params=KEY).json()
    urls = [image["restore_preview_url"], info["preview_url"], info["patches"][0]["patch_url"], info["patches"][0]["mask_url"]]
    images = []
    for url in urls:
        response = client.get(url)
        assert response.status_code == 200, url
        images.append(cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR))
    return images


@pytest.fixture(scope="module")
def pool():
    with ProcessPoolExecutor(max_workers=2) as executor:
        yield executor


def test_old_png_project_opens_and_can_be_undone(tmp_path, monkeypatch):
    client, restore, _job_dir = _old_project(tmp_path, monkeypatch)
    preview, _same, patch, _mask = _open(client)
    assert np.array_equal(preview, cv2.imread(str(restore / "preview.png")))
    assert np.array_equal(patch, cv2.imread(str(restore / f"patches/{OLD_JOB}_patch.png")))
    assert client.post("/api/restore/patch/remove", json={**KEY, "patch_id": OLD_JOB}).json()["patches"] == []


def _convert(restore, pool):
    return convert.convert_page(restore, pool, lambda: True)


def test_conversion_keeps_pixels_times_and_masks(tmp_path, monkeypatch, pool):
    client, restore, job_dir = _old_project(tmp_path, monkeypatch)
    before = _open(client)
    result = _convert(restore, pool)
    assert result["converted"] == 4 and result["saved"] > 0 and not result["skipped"]
    assert all(np.array_equal(a, b) for a, b in zip(before, _open(client)))
    assert sorted(path.name for path in restore.rglob("*.png")) == sorted(["crop_mask.png", f"{OLD_JOB}_mask.png"])
    assert (job_dir / "crop_after.webp").samefile(restore / f"patches/{OLD_JOB}_patch.webp")
    assert json.loads((restore / "state.json").read_text())["patches"][0]["patch_png"] == f"patches/{OLD_JOB}_patch.webp"
    assert convert.last_change(app.session_dir("s1")) < 1_700_000_001  # 변환했다고 '최근에 바뀐 프로젝트'가 되지 않는다
    assert _convert(restore, pool)["converted"] == 0


@pytest.mark.parametrize("step", ["encode", "first_rename", "state", "delete"])
def test_interrupted_conversion_stays_readable_and_finishes_on_rerun(tmp_path, monkeypatch, pool, step):
    client, restore, _job_dir = _old_project(tmp_path, monkeypatch)
    before = _open(client)

    class Killed(BaseException):
        pass

    def die(*_args, **_kwargs):
        raise Killed

    with monkeypatch.context() as patched:
        if step == "encode":
            (restore / "patches" / f".{OLD_JOB}_patch{convert.TEMP_MARK}").write_bytes(b"half")
            patched.setattr(convert, "groups_of_same_content", die)
        elif step == "first_rename":
            real, calls = os.replace, []

            def replace(source, target):
                if str(target).endswith(".webp"):
                    calls.append(target)
                    if len(calls) == 2:
                        raise Killed
                return real(source, target)

            patched.setattr(convert.os, "replace", replace)
        elif step == "state":
            patched.setattr(convert, "update_state", die)
        else:
            patched.setattr(convert.Path, "unlink", lambda self, missing_ok=False: die() if self.suffix == ".png" else os.path.exists(self) and os.unlink(self))
        with pytest.raises(Killed):
            _convert(restore, pool)
    assert all(np.array_equal(a, b) for a, b in zip(before, _open(client)))  # 끊긴 상태로도 열린다
    _convert(restore, pool)
    assert all(np.array_equal(a, b) for a, b in zip(before, _open(client)))
    assert not [path for path in restore.rglob("*.png") if "mask" not in path.name]
    assert not list(restore.rglob(f"*{convert.TEMP_MARK}"))


def test_conversion_leaves_png_when_pixels_differ_or_app_starts(tmp_path, monkeypatch, pool):
    _client_, restore, _job_dir = _old_project(tmp_path, monkeypatch)
    files = {path: path.read_bytes() for path in restore.rglob("*") if path.is_file()}
    assert convert.convert_page(restore, pool, lambda: False)["stopped"]
    assert files == {path: path.read_bytes() for path in restore.rglob("*") if path.is_file()}
    store.write_webp(Image.new("RGB", (160, 200)), restore / "preview.webp")
    result = _convert(restore, pool)
    assert [Path(path).name for path, _reason in result["skipped"]] == ["preview.png"] and (restore / "preview.png").exists()


def test_projects_that_must_not_be_touched_are_skipped(tmp_path, monkeypatch):
    _old_project(tmp_path, monkeypatch)
    root = tmp_path / "sessions"
    (root / "linked").symlink_to(root / "s1")
    chosen, skipped = convert.select(root, [], "")
    assert [path.name for path in chosen] == ["s1"] and [name for name, _reason in skipped] == ["linked"]
    monkeypatch.setattr(convert, "busy_reason", lambda server, project: "앱이 처리 중")
    assert convert.select(root, ["s1"], "")[0] == []
    monkeypatch.undo()
    (root / "s1/work/note.txt").write_text("방금 고침")
    chosen, skipped = convert.select(root, ["s1"], "")
    assert chosen == [] and "24시간" in skipped[0][1]
