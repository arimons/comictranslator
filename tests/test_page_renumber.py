from PIL import Image

import app
from pipeline.manual_guidance import load_json, write_json
from pipeline.page_renumber import renumber_session_pages


def test_renumber_session_pages_handles_overlaps_symlinks_orphans_and_work(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    ext_dir = tmp_path / "external_raw"
    ext_dir.mkdir()
    ext1 = ext_dir / "DL-Raw.Net_1.jpg"
    ext3 = ext_dir / "DL-Raw.Net_3.jpg"
    Image.new("RGB", (400, 600), (20, 30, 40)).save(ext1, format="JPEG")
    Image.new("RGB", (400, 600), (60, 70, 80)).save(ext3, format="JPEG")
    ext1_bytes = ext1.read_bytes()

    data = app.ensure_session("vol_test")
    base = app.session_dir("vol_test")
    input_dir = base / "input"
    input_dir.mkdir(parents=True, exist_ok=True)

    # 00001(심볼릭 링크), 00002_p01_R(파생 PNG), 00002_p02_L(파생 PNG), 00003(심볼릭 링크)
    # → 00001.jpg, 00002.png, 00003.png, 00004.jpg (00003이 old_id이면서 동시에 new_id!)
    p1 = input_dir / "001.jpg"
    p1.symlink_to(ext1)
    p2r = input_dir / "002_p01_R.png"
    p2l = input_dir / "002_p02_L.png"
    Image.new("RGB", (400, 600), (200, 10, 10)).save(p2r, format="PNG")
    Image.new("RGB", (400, 600), (10, 200, 10)).save(p2l, format="PNG")
    p3 = input_dir / "00003.jpg"
    p3.symlink_to(ext3)

    data["images"] = [
        {"id": "001", "name": "001.jpg", "input_path": str(p1), "input_storage": "source"},
        {"id": "002_p01_R", "name": "002_p01_R.png", "input_path": str(p2r), "input_storage": "derived"},
        {"id": "002_p02_L", "name": "002_p02_L.png", "input_path": str(p2l), "input_storage": "derived"},
        {"id": "00003", "name": "00003.jpg", "input_path": str(p3), "input_storage": "source"},
    ]
    app.save_session(data)

    # 연관 작업 산출물 세팅
    write_json(base / "work/json/001_regions.json", {"image": str(p1), "regions": [{"region_id": 1}]})
    write_json(base / "work/json/001_export_recovery.json", {"status": "generated", "final_path": str(base / "output/final/001_final.jpg")})
    write_json(base / "work/json/002_p02_L_cv.json", [{"label": "left_page"}])
    write_json(base / "work/json/00003_cv.json", [{"label": "third_page"}])
    # 충돌 위험이 있는 고아 파일(비활성 ID 00002_cv.json)
    write_json(base / "work/json/00002_cv.json", [{"label": "stale_orphan"}])

    write_json(base / "work/speakers/001.json", {"by_tg": {"1": "c1"}})
    write_json(base / "work/page_policy/00003.json", {"excluded": True})
    (base / "work/restore/001").mkdir(parents=True, exist_ok=True)
    write_json(base / "work/restore/001/state.json", {"patches": [{"id": "p1"}]})
    (base / "output/final").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (400, 600), (99, 99, 99)).save(base / "output/final/001_final.jpg", format="JPEG")

    loaded = app.load_session("vol_test")
    res = renumber_session_pages(
        session_base=base,
        images=loaded["images"],
        sort_fn=app.sorted_image_records,
        save_fn=app.save_session,
        session_data=loaded,
    )
    assert res["total"] == 4
    assert res["renamed_pages"] == 4
    assert res["quarantined_orphans"] == 1

    after = app.load_session("vol_test")
    assert [i["id"] for i in after["images"]] == ["00001", "00002", "00003", "00004"]
    assert [i["name"] for i in after["images"]] == ["00001.jpg", "00002.png", "00003.png", "00004.jpg"]

    # 외부 원본 무손상 및 심볼릭 링크 유지 확인
    assert ext1.read_bytes() == ext1_bytes
    assert (input_dir / "00001.jpg").is_symlink()
    assert (input_dir / "00004.jpg").is_symlink()

    # 연관 산출물 이동 및 고아 파일 격리 확인
    assert load_json(base / "work/json/00003_cv.json") == [{"label": "left_page"}]
    assert load_json(base / "work/json/00004_cv.json") == [{"label": "third_page"}]
    assert not (base / "work/json/00002_cv.json").exists()
    assert load_json(base / "work/orphan_before_renumber/work/json/00002_cv.json") == [{"label": "stale_orphan"}]
    assert load_json(base / "work/speakers/00001.json") == {"by_tg": {"1": "c1"}}
    assert load_json(base / "work/page_policy/00004.json") == {"excluded": True}
    assert load_json(base / "work/restore/00001/state.json") == {"patches": [{"id": "p1"}]}
    assert (base / "output/final/00001_final.jpg").is_file()
    assert load_json(base / "work/json/00001_export_recovery.json")["final_path"].endswith("output/final/00001_final.jpg")
    assert load_json(base / "work/json/00001_regions.json")["image"].endswith("input/00001.jpg")

    # 재실행 시 idempotent(변경 0건)
    again = renumber_session_pages(
        session_base=base,
        images=after["images"],
        sort_fn=app.sorted_image_records,
        save_fn=app.save_session,
        session_data=after,
    )
    assert again["renamed_pages"] == 0
