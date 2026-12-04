"""History extension (required by section 12). Generates a labelled, seeded, normal-operation baseline
of HISTORY_DAYS daily rows per DMA *before* that DMA's first real row. Real rows are never modified.

Generator model (documented in docs/DATA_NOTE.md):
  metered  = base_metered * (1 + 0.03*weekly + N(0, 0.015))
  loss     = base_loss    * (1 + N(0, 0.05))            (apparent loss small and steady)
  inflow   = metered + loss
  night    = base_night   * (1 + 0.01*weekly + N(0, 0.015))   (kept < inflow/24)
where weekly = sin(2*pi*dow/7) and base_* come from the DMA's earliest real 'ok' row."""
import csv
import math
from datetime import timedelta

import numpy as np

from . import db
from .config import GEN_DIR, HISTORY_DAYS, SEED
from .ingest import iso, parse_ts
from .logs import log_event

GEN_SOURCE = "generated:history-v1"


def generate_history():
    rng = np.random.default_rng(SEED)
    rows = []
    for d in db.q("SELECT dma_id FROM dma_master ORDER BY dma_id"):
        real = db.q("SELECT * FROM dma_metrics WHERE dma_id=? AND source NOT LIKE 'generated%' "
                    "ORDER BY ts", (d["dma_id"],))
        ok = [r for r in real if r["data_quality_flags"] == "ok"]
        if not ok:
            continue
        b = ok[0]
        first_ts = parse_ts(real[0]["ts"])
        base_loss = max(b["inflow_kl"] - b["metered_consumption_kl"], 0.02 * b["inflow_kl"])
        for k in range(HISTORY_DAYS, 0, -1):
            t = first_ts - timedelta(days=k)
            weekly = math.sin(2 * math.pi * t.weekday() / 7)
            met = b["metered_consumption_kl"] * (1 + 0.03 * weekly + rng.normal(0, 0.015))
            loss = base_loss * (1 + rng.normal(0, 0.05))
            inflow = met + loss
            night = b["night_flow_kl_h"] * (1 + 0.01 * weekly + rng.normal(0, 0.015))
            night = min(night, inflow / 24 * 0.95)
            rows.append({"dma_id": d["dma_id"], "ts": iso(t), "metered_consumption_kl": round(met, 1),
                         "night_flow_kl_h": round(night, 2), "inflow_kl": round(inflow, 1),
                         "data_quality_flags": "ok", "ground_truth_tag": "generated_normal",
                         "source": GEN_SOURCE, "ingested_at": db.now_iso()})
    db.exmany("INSERT OR IGNORE INTO dma_metrics (dma_id, ts, metered_consumption_kl, night_flow_kl_h, "
              "inflow_kl, data_quality_flags, ground_truth_tag, source, ingested_at) VALUES "
              "(:dma_id,:ts,:metered_consumption_kl,:night_flow_kl_h,:inflow_kl,:data_quality_flags,"
              ":ground_truth_tag,:source,:ingested_at)", rows)
    GEN_DIR.mkdir(parents=True, exist_ok=True)
    out = GEN_DIR / "dma_metrics_generated.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["dma_id", "ts", "metered_consumption_kl", "night_flow_kl_h",
                                          "inflow_kl", "data_quality_flags", "ground_truth_tag", "source"],
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    log_event("history_generated", rows=len(rows), days=HISTORY_DAYS, seed=SEED, file=str(out))
    return {"kind": "dma_metrics", "source": GEN_SOURCE, "accepted": len(rows), "rejected": 0,
            "file": str(out)}
