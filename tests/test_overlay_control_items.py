"""완성본에 그려진 글은 Overlay 화면에도 편집 상자가 있어야 한다."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
REGION = {"region_id": 9, "region_ref": "tg:9", "type": "bubble", "bubble_rect": [0, 0, 100, 100]}
CLUSTERS = [
    {"sentence_id": 901, "source_region_id": 9, "source_segment_index": 1, "resolved_region_ref": "tg:9", "text_translated": "가"},
    {"sentence_id": 902, "source_region_id": 9, "source_segment_index": 2, "resolved_region_ref": "tg:9", "text_translated": "나"},
]
MERGED = {"9": {"region_ref": "tg:9", "region_id": 9, "source_segment_index": None, "text_layout": "가\n나", "bbox": [0, 0, 100, 100]}}
SEGMENTS = {f"9:{n}": {"region_ref": "tg:9", "region_id": 9, "source_segment_index": n, "text_layout": "가", "bbox": [0, 0, 50, 50]} for n in (1, 2)}


@pytest.mark.parametrize("layout,mode,expected", [
    (MERGED, None, ["tg:9"]),
    (MERGED, "merge", ["tg:9"]),
    (MERGED, "split", ["tg:9#1", "tg:9#2"]),
    (SEGMENTS, None, ["tg:9#1", "tg:9#2"]),
    ({**MERGED, **SEGMENTS}, None, ["tg:9#1", "tg:9#2"]),
    ({}, None, ["tg:9#1", "tg:9#2"]),
    ({}, "merge", ["tg:9"]),
])
def test_every_drawn_text_has_one_editor_box(tmp_path, layout, mode, expected):
    node, esbuild = shutil.which("node"), FRONTEND / "node_modules/.bin/esbuild"
    if not node or not esbuild.exists():
        pytest.skip("Node와 frontend/node_modules가 필요합니다.")
    bundle = tmp_path / "lib.mjs"
    subprocess.run([str(esbuild), str(FRONTEND / "src/lib.js"), "--bundle", "--format=esm", "--platform=node", f"--outfile={bundle}"],
                   check=True, capture_output=True)
    image = {"id": "p", "regions": {"regions": [REGION]}, "integrated": {"clusters": CLUSTERS}, "overlay_layout": {"regions": layout}}
    guidance = {"regions": {"tg:9": {"segment_mode": mode}} if mode else {}}
    script = tmp_path / "run.mjs"
    script.write_text(f"import {{overlayControlItems}} from './lib.mjs';\n"
                      f"console.log(JSON.stringify(overlayControlItems({json.dumps(image)}, {json.dumps(guidance)}).map((item) => item.overlay_key)));")
    out = subprocess.run([node, str(script)], check=True, capture_output=True, text=True).stdout
    assert sorted(json.loads(out)) == expected
