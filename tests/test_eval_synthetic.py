"""Smoke test for app/eval_synthetic.py (N=3, few perturbations). Report goes to pytest's tmp folder, never docs/."""
from app import eval_synthetic as ev
from app import service
from app.config import ROLE_WEIGHTS


def test_eval_synthetic_smoke(tmp_path):
    before = dict(ROLE_WEIGHTS)
    out = tmp_path / "synthetic_eval_results.md"
    r = ev.run(n=3, seed=7, out=out, perturbations=5, dual=2)
    text = out.read_text(encoding="utf-8")
    for heading in ("## Detection per event type", "## Safe-behaviour checks", "## Ablation", "## Weight sensitivity",
                    "## Summary", "## Trials"):
        assert heading in text
    assert r["n"] == 3 and len(r["trials"]) == 3 and r["sensitivity"]["pairs"] == 15
    rates = [v[k] for v in r["per_type"].values() for k in ("precision", "recall") if v.get(k) is not None]
    rates += [v for v in r["checks"].values() if isinstance(v, float)]
    assert all(0.0 <= x <= 1.0 for x in rates)
    eps = 1e-9  # float rounding: a mean of all-1.0 taus can print as 0.9999999999999997
    assert -1.0 <= r["sensitivity"]["min_tau"] <= r["sensitivity"]["mean_tau"] + eps <= 1.0 + eps
    for role in ev.ROLES:  # whole-ranking ablation metrics
        a = r["ablation"][f"{role} off"]
        assert -1.0 <= a["tau_min"] <= a["tau_mean"] + eps <= 1.0 + eps
        assert 0.0 <= a["order_changed"] <= 1.0 and 0.0 <= a["rank_shift"] <= 7.0
        assert (a["order_changed"] == 0.0) == (a["rank_shift"] == 0.0)
    assert "ranking tau mean" in text
    du = r["dual"]  # competing leaks: one critical-site DMA vs one without
    assert "## Competing leaks (one crew)" in text and du["n"] == 2 == len(du["trials"])
    assert 0 <= du["site_first_on"] <= 2 and 0 <= du["flipped"] <= 2
    for d in du["trials"]:
        assert d["site_dma"] != d["other"] and d["site_types"] and d["exposure_site"] > 0
        assert abs(d["pct_site"] - d["pct_other"]) <= 0.05 * max(d["pct_site"], d["pct_other"]) + 0.1
    # state restored: weights and every role switch
    assert dict(ROLE_WEIGHTS) == before
    assert all(service.role_enabled(x) for x in ev.ROLES + ["fusion"])
