from __future__ import annotations

import json
import os

import pytest

from pipeline.page_rebase import rebase_on_final, restore_before_rebase


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    base = tmp_path / "project"
    _write(tmp_path / "library/p1.png", "원본")
    (base / "input").mkdir(parents=True)
    (base / "input/p1.png").symlink_to(tmp_path / "library/p1.png")
    _write(base / "output/final/p1_final.jpg", "통번역")
    _write(base / "work/json/p1_regions.json", "{}")
    _write(base / "work/json/p1_export_recovery.json", json.dumps({"status": "generated", "final_path": "old"}))
    _write(base / "work/json/p1_2_regions.json", "다른 페이지")
    _write(base / "work/restore/p1/state.json", "패치")
    _write(base / "work/page_policy/p1.json", "정책")
    return base


def _rebase(base):
    return rebase_on_final(base=base, stem="p1", stems=["p1", "p1_2"], input_path=base / "input/p1.png",
                           final_path=base / "output/final/p1_final.jpg", item={"id": "p1", "name": "p1.png", "input_path": str(base / "input/p1.png")})


def test_rebase_moves_page_files_and_keeps_others(project):
    target = _rebase(project)
    assert target.name == "p1.jpg" and target.read_text(encoding="utf-8") == "통번역"
    assert not os.path.lexists(project / "input/p1.png")
    for name in ("output/final/p1_final.jpg", "work/json/p1_regions.json", "work/json/p1_export_recovery.json", "work/restore/p1"):
        assert not (project / name).exists()
    assert (project / "work/json/p1_2_regions.json").exists()
    assert (project / "work/page_policy/p1.json").exists()


def test_undo_restores_source_link_and_keeps_later_edits(project, tmp_path):
    target = _rebase(project)
    _write(project / "work/json/p1_regions.json", "전환 뒤 편집")
    item = restore_before_rebase(base=project, stem="p1", stems=["p1", "p1_2"], input_path=target)
    link = project / "input/p1.png"
    assert link.is_symlink() and link.resolve() == (tmp_path / "library/p1.png").resolve()
    assert item["input_path"] == str(link) and not target.exists()
    assert (project / "work/json/p1_regions.json").read_text(encoding="utf-8") == "{}"
    assert (project / "work/restore/p1/state.json").exists()
    assert (project / "work/page_rebase/p1/after_1/work/json/@_regions.json").read_text(encoding="utf-8") == "전환 뒤 편집"
    with pytest.raises(FileNotFoundError):
        restore_before_rebase(base=project, stem="p1", stems=["p1"], input_path=link)


def test_undo_follows_renumbered_page(project):
    target = _rebase(project)
    (project / "work/page_rebase/p1").rename(project / "work/page_rebase/00001")
    renamed = target.with_name("00001.jpg")
    target.rename(renamed)
    item = restore_before_rebase(base=project, stem="00001", stems=["00001"], input_path=renamed)
    assert (item["id"], item["name"]) == ("00001", "00001.png")
    recovery = json.loads((project / "work/json/00001_export_recovery.json").read_text(encoding="utf-8"))
    assert recovery["final_path"].endswith("00001_final.jpg")


def test_failed_move_puts_everything_back(project, monkeypatch):
    real, calls = os.rename, []

    def flaky(source, target):
        calls.append(source)
        if len(calls) == 3:
            raise OSError("디스크 오류")
        real(source, target)

    monkeypatch.setattr("pipeline.page_rebase.os.rename", flaky)
    with pytest.raises(OSError):
        _rebase(project)
    assert (project / "input/p1.png").is_symlink()
    assert (project / "work/json/p1_regions.json").exists() and (project / "output/final/p1_final.jpg").exists()
    assert not (project / "work/page_rebase/p1/1").exists()
