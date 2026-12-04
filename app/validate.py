"""Offline validation (ground_truth_tag is used HERE ONLY, never in ranking).
Replays every real/scenario/holdout metric row as if it were the latest reading and checks the temporal
role's pattern classification against ground_truth_tag. Writes docs/validation_results.md.
  python -m app.validate"""
from pathlib import Path

from . import db, ingest
from .config import DATA_PACK, ROOT
from .intel import temporal

TAG_TO_LABEL = {"physical_leak_onset": "leak", "billing_batch_artifact": "artifact", "heat_demand_surge": "demand",
                None: "normal", "": "normal", "ok": "normal"}


def predicted(out):
    p = set(out["patterns"])
    labels = set()
    if "billing_artifact" in p:
        labels.add("artifact")
    if {"night_flow_uplift", "apparent_loss_widening"} & p:
        labels.add("leak")
    if "demand_surge" in p:
        labels.add("demand")
    return labels or {"normal"}


def main():
    ingest.load_baseline()
    for s in ("scenario_a_billing_spike", "scenario_d_combined_stress"):
        ingest.ingest_csv_file("dma_metrics", DATA_PACK / "scenarios" / s / "dma_metrics_overlay.csv", s)
    ingest.apply_holdout()
    rows = db.q("SELECT * FROM dma_metrics WHERE source NOT LIKE 'generated%' ORDER BY dma_id, ts")
    lines, tp, fp, fn, tn, correct = [], 0, 0, 0, 0, 0
    for r in rows:
        out = temporal.analyse_dma(r["dma_id"], ingest.parse_ts(r["ts"]))
        truth = TAG_TO_LABEL.get(r["ground_truth_tag"], r["ground_truth_tag"])
        pred = predicted(out)
        ok = truth in pred and not (truth == "normal" and pred != {"normal"})
        correct += ok
        is_leak_t, is_leak_p = truth == "leak", "leak" in pred
        tp += is_leak_t and is_leak_p
        fp += (not is_leak_t) and is_leak_p
        fn += is_leak_t and not is_leak_p
        tn += (not is_leak_t) and not is_leak_p
        lines.append(f"| {r['dma_id']} | {r['ts'][:10]} | {r['source']} | {truth} | {', '.join(sorted(pred))} | "
                     f"{'yes' if ok else 'NO'} | {out['data'].get('night_flow_pct', '')} |")
    prec = tp / (tp + fp) if tp + fp else 0
    rec = tp / (tp + fn) if tp + fn else 0
    md = ["# Offline validation - temporal role", "",
          "Ground-truth tags are read only by this script; the ranking never sees them.", "",
          f"- Rows evaluated: {len(rows)} (real samples, scenario A/D overlays, holdout injection)",
          f"- Pattern accuracy: {correct}/{len(rows)}",
          f"- Leak detection: precision {prec:.2f}, recall {rec:.2f} (TP {tp}, FP {fp}, FN {fn}, TN {tn})",
          "- Caveat: very small labelled set; baselines are generated history (see DATA_NOTE.md).",
          "- Note: a leak 'FP' on DMA-MDP-007 2025-12-03 (Scenario D, tagged heat_demand_surge) is expected: "
          "night flow is still ~+60% from the 11-30 leak, so the platform reports a multi-cause (leak + demand).", "",
          "| DMA | day | source | truth | predicted | match | night-flow % vs baseline |",
          "|---|---|---|---|---|---|---|"] + lines
    out = ROOT / "docs" / "validation_results.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md[:8]))
    print(f"\nwritten {out}")
    ingest.load_baseline()  # leave a clean baseline behind


if __name__ == "__main__":
    main()
