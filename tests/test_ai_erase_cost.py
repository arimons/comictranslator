"""AI 지우기 비용 추정(2026-12-06): 지난 기록의 요청 크기→비용 맞춤으로 보내기 전에 추정한다."""
import json
import math

from pipeline import ai_erase_cost as cost


def _write_state(root, project, page, patches):
    path = root / project / "work" / "restore" / page / "state.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"patches": patches}), encoding="utf-8")


def test_fit_recovers_sqrt_megapixel_relation_and_estimates_bigger_crops_higher(tmp_path):
    patches = []
    for i in range(20):
        w, h = 800 + i * 40, 900 + i * 50
        price = 0.004 + 0.016 * math.sqrt(w * h / 1e6)
        patches.append({"engine": "ai-erase", "params": {"model": "m1"}, "usage": {"request_size": [w, h], "estimated_cost_usd": price}})
    patches.append({"engine": "ai-erase", "params": {"model": "other"}, "usage": {"request_size": [100, 100], "estimated_cost_usd": 9.0}})
    _write_state(tmp_path, "p1", "00001", patches)

    fit = cost.fit_cost_model(cost.collect_samples(tmp_path, "m1"))
    assert fit["samples"] == 20
    assert abs(fit["a"] - 0.004) < 1e-6 and abs(fit["b"] - 0.016) < 1e-6
    small = cost.estimate_cost(fit, 800, 912)
    large = cost.estimate_cost(fit, 1360, 1920)
    assert small["low_usd"] <= small["estimated_cost_usd"] <= small["high_usd"]
    assert large["estimated_cost_usd"] > small["estimated_cost_usd"]


def test_too_few_samples_gives_no_estimate(tmp_path):
    _write_state(tmp_path, "p1", "00001", [{"engine": "ai-erase", "params": {"model": "m1"}, "usage": {"request_size": [800, 900], "estimated_cost_usd": 0.02}}])
    assert cost.fit_cost_model(cost.collect_samples(tmp_path, "m1")) is None
    assert cost.estimate_cost(None, 800, 900) is None
