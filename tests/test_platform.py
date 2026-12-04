"""Automated ingest + scenario tests.  Run:  python -m pytest -q"""
import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

from app import ingest, service  # noqa: E402
from app.config import DATA_PACK  # noqa: E402


def queue():
    service.bump()
    return {i["dma_id"]: i for i in service.compute_queue(store=False)["items"]}


def setup_function(_):
    ingest.load_baseline()


def test_invalid_rows_all_rejected():
    r = ingest.ingest_csv_file("dma_metrics", DATA_PACK / "samples" / "invalid_ingest.csv")
    assert r["accepted"] == 0 and r["rejected"] == 6


def test_generated_history_labelled_and_originals_untouched():
    from app import db
    gen = db.q("SELECT COUNT(*) n FROM dma_metrics WHERE source LIKE 'generated%'")[0]["n"]
    orig = db.q("SELECT * FROM dma_metrics WHERE dma_id='DMA-GUL-014' AND ts='2025-12-01T00:00:00Z'")[0]
    assert gen >= 8 * 28 and orig["night_flow_kl_h"] == 21.5 and orig["source"] == "samples/dma_metrics.csv"


def test_scenario_b_verification_first_not_overconfident():
    ingest.replay_scenario("B")
    d = queue()["DMA-DHN-003"]
    assert d["next_step_code"] == "verify_reports"
    assert d["review_required"] and d["confidence"] < 0.75
    assert "R2_reports_vs_flat_scada" in d["policy_trace"]


def test_scenario_c_degraded_per_dma():
    ingest.replay_scenario("C")
    q = queue()
    assert q["DMA-GUL-014"]["degraded"] and q["DMA-GUL-014"]["confidence"] <= 0.5
    assert q["DMA-MDP-007"]["degraded"] and q["DMA-MDP-007"]["confidence"] <= 0.35
    assert not q["DMA-DHN-003"]["degraded"]


def test_tie_break_b_then_c_on_one_baseline():
    """Tie-break replay: reset -> B -> C. C must not undo B's report-flood handling, and B must not hide C's
    per-DMA degradation."""
    ingest.replay_scenario("B")
    dhn_after_b = queue()["DMA-DHN-003"]
    ingest.replay_scenario("C")
    q = queue()
    dhn = q["DMA-DHN-003"]
    assert dhn["next_step_code"] == "verify_reports" and dhn["review_required"] and dhn["confidence"] < 0.75
    assert "R2_reports_vs_flat_scada" in dhn["policy_trace"]
    assert not dhn["degraded"] and dhn["priority"] == dhn_after_b["priority"]  # live sensor: C leaves it alone
    gul, mdp = q["DMA-GUL-014"], q["DMA-MDP-007"]
    assert gul["degraded"] and gul["confidence"] <= 0.5 and gul["review_required"]
    assert gul["next_step"].startswith("PROVISIONAL")
    assert mdp["degraded"] and mdp["confidence"] <= 0.35 and mdp["review_required"]


def test_r10_verify_first_after_clock_advance_needs_review():
    """R10: reset -> B -> A moves the data clock on and B's reports decay below R2, but the next step is still
    verify_reports, so the item must stay review_required with confidence <= 0.60."""
    ingest.replay_scenario("B")
    ingest.replay_scenario("A")
    d = queue()["DMA-DHN-003"]
    assert d["next_step_code"] == "verify_reports"
    assert d["review_required"] and d["confidence"] <= 0.60
    assert "R10_verify_first_cap" in d["policy_trace"]


def test_r11_pure_social_flood_needs_verification():
    """R11: 8 near-duplicate social reports on a DMA with flat metrics collapse to ~one low-weight cluster, but must
    still lead to verify_reports + human review (never a silent 'monitor')."""
    ends = ["", "!!", " pls help", " again", " WASA??", " since morning", " - still nothing", "!!!"]
    rows = [{"report_id": f"RPT-T11-{i}", "ts": f"2025-12-01T17:{20 + 4 * i:02d}:00Z", "channel": "social",
             "text": f"Uttara Sector 7 no water{e}", "language": "en", "landmark": "Uttara Sector 7",
             "dma_id_hint": "DMA-UTT-011" if i % 2 else "", "lat": "", "lon": "", "duplicate_of": ""}
            for i, e in enumerate(ends)]
    assert ingest.ingest_rows("citizen_reports", rows, "test_r11")["accepted"] == 8
    d = queue()["DMA-UTT-011"]
    assert "report_flood" in d["patterns"] and not d["degraded"]
    assert d["next_step_code"] == "verify_reports" and d["review_required"]
    assert "R11_flood_needs_verification" in d["policy_trace"] and d["confidence"] <= 0.60


def test_scenario_a_billing_artifact():
    ingest.replay_scenario("A")
    assert queue()["DMA-JTR-002"]["next_step_code"] == "billing_review"


def test_scenario_e_case_closed_and_rank_refresh():
    from app import cases
    before = queue()["DMA-GUL-014"]["priority"]
    ingest.replay_scenario("E")
    c = cases.get_case("CASE-WO-8831")
    assert c["status"] == "resolved" and c["owner"] == "crew_lead_night"
    assert queue()["DMA-GUL-014"]["priority"] < before / 2


def test_role_down_fuses_remaining():
    from app import db
    db.set_state("role_enabled:reports", False)
    d = queue()["DMA-GUL-014"]
    db.set_state("role_enabled:reports", True)
    assert d["review_required"] and "R6_role_unavailable" in d["policy_trace"]
