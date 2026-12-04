"""Role 1 - Temporal / NRW anomaly.
Per DMA, compares the latest observation with the DMA's OWN baseline (never absolute levels):
  * robust z-score (median / MAD, floor 3% of median) for night flow and apparent loss
  * CUSUM on standardised night-flow residuals over the last 7 days (drift onset)
  * IsolationForest on baseline days as a second, learned opinion
  * pattern classifier: night_flow_uplift, apparent_loss_widening, billing_artifact, demand_surge
Overlay flags (stale/estimated) lower confidence while keeping last known readings and their timestamps."""
from datetime import timedelta

import numpy as np

from .. import db
from ..ingest import parse_ts

BASELINE_DAYS = 31
BASELINE_GAP_DAYS = 3      # exclude the most recent days so an ongoing onset does not leak into the baseline
FRESH_HOURS = 48


def _robust(values, floor_frac):
    v = np.asarray(values, dtype=float)
    med = float(np.median(v))
    mad = float(np.median(np.abs(v - med))) * 1.4826
    return med, max(mad, abs(med) * floor_frac, 1e-6)


def _iforest(base_rows, latest):
    try:
        from sklearn.ensemble import IsolationForest
        X = np.array([[r["night_flow_kl_h"], (r["inflow_kl"] - r["metered_consumption_kl"]) / r["inflow_kl"]]
                      for r in base_rows])
        if len(X) < 10:
            return None
        m = IsolationForest(n_estimators=50, contamination=0.05, random_state=42).fit(X)
        x = np.array([[latest["night_flow_kl_h"],
                       (latest["inflow_kl"] - latest["metered_consumption_kl"]) / latest["inflow_kl"]]])
        return bool(m.predict(x)[0] == -1), float(-m.score_samples(x)[0])
    except Exception:
        return None


def analyse_dma(dma_id, as_of):
    rows = db.q("SELECT * FROM dma_metrics WHERE dma_id=? AND ts<=? ORDER BY ts",
                (dma_id, as_of.isoformat().replace("+00:00", "Z")))
    out = {"role": "temporal", "available": True, "score": 0.0, "confidence": 0.3, "patterns": [],
           "evidence": [], "caveats": [], "alternatives": [], "data": {}}
    if not rows:
        out["caveats"].append("No metric history for this DMA")
        out["confidence"] = 0.1
        return out
    latest = rows[-1]
    lt = parse_ts(latest["ts"])
    flags = set((latest["data_quality_flags"] or "ok").split("|"))
    base = [r for r in rows
            if lt - timedelta(days=BASELINE_DAYS) <= parse_ts(r["ts"]) <= lt - timedelta(days=BASELINE_GAP_DAYS)
            and r["data_quality_flags"] == "ok" and r["inflow_kl"] is not None
            and r["inflow_kl"] - r["metered_consumption_kl"] >= 0]
    n_generated = sum(1 for r in base if (r["source"] or "").startswith("generated"))
    out["data"].update({"latest_ts": latest["ts"], "baseline_days": len(base), "baseline_generated": n_generated,
                        "night_flow": latest["night_flow_kl_h"], "inflow": latest["inflow_kl"],
                        "metered": latest["metered_consumption_kl"], "flags": sorted(flags)})
    if len(base) < 5:
        out["caveats"].append(f"Baseline too short ({len(base)} days)")
        out["confidence"] = 0.2
        return out

    nf_med, nf_sd = _robust([r["night_flow_kl_h"] for r in base], 0.03)
    al_vals = [r["inflow_kl"] - r["metered_consumption_kl"] for r in base]
    al_med, al_sd = _robust(al_vals, 0.0)
    al_sd = max(al_sd, 0.01 * float(np.median([r["inflow_kl"] for r in base])))
    met_med, met_sd = _robust([r["metered_consumption_kl"] for r in base], 0.02)
    in_med, _ = _robust([r["inflow_kl"] for r in base], 0.02)

    nf, met, inflow = latest["night_flow_kl_h"], latest["metered_consumption_kl"], latest["inflow_kl"]
    al = (inflow - met) if inflow is not None else None
    z_nf = (nf - nf_med) / nf_sd
    z_al = (al - al_med) / al_sd if al is not None else 0.0
    nf_pct = (nf - nf_med) / nf_med * 100
    met_pct = (met - met_med) / met_med * 100
    in_pct = (inflow - in_med) / in_med * 100 if inflow is not None else 0.0

    # CUSUM over the last 7 observations (daily + intraday checks)
    recent = [r for r in rows if parse_ts(r["ts"]) > lt - timedelta(days=7)]
    S, onset, cusum_max = 0.0, None, 0.0
    for r in recent:
        z = (r["night_flow_kl_h"] - nf_med) / nf_sd
        S = max(0.0, S + z - 0.5)
        if S > 0 and onset is None and z >= 1.5:
            onset = r["ts"][:10]
        if S == 0:
            onset = None
        cusum_max = max(cusum_max, S)
    drift = cusum_max >= 4.0

    # NRW band: two independent estimators of excess loss (kL/day)
    est_nf = max(0.0, (nf - nf_med) * 24)
    est_al = max(0.0, (al - al_med)) if al is not None else 0.0
    band = sorted([round(est_nf), round(est_al)])
    d = out["data"]
    d.update({"night_flow_baseline": round(nf_med, 2), "night_flow_pct": round(nf_pct, 1),
              "z_night_flow": round(z_nf, 2), "apparent_loss": round(al, 1) if al is not None else None,
              "apparent_loss_baseline": round(al_med, 1), "z_apparent_loss": round(z_al, 2),
              "metered_pct": round(met_pct, 1), "inflow_pct": round(in_pct, 1),
              "cusum": round(cusum_max, 2), "cusum_onset": onset if drift else None,
              "nrw_band_kl_day": band})

    billing = ("billing_batch" in flags) or (al is not None and al < 0)
    widening_pre = z_al >= 3
    demand_any = met_pct > 6 and in_pct > 5 and (not widening_pre or met_pct > 12)
    demand = demand_any and abs(nf_pct) < 5
    if billing:
        out["patterns"].append("billing_artifact")
        out["evidence"].append(f"Apparent loss {al:.0f} kL (negative): metered rose {met_pct:+.0f}% while inflow "
                               f"moved {in_pct:+.0f}% -> billing/meter artifact signature")
        out["alternatives"] = ["Physical loss: ruled out for this reading (inflow and night flow flat)",
                               "Billing batch artifact: most likely"]
        score = 0.1
    else:
        uplift = z_nf >= 3 and nf_pct >= 5
        widening = z_al >= 3
        if uplift:
            out["patterns"].append("night_flow_uplift")
            out["evidence"].append(f"Night flow {nf:.1f} kL/h = {nf_pct:+.0f}% vs {len(base)}-day baseline "
                                   f"{nf_med:.1f} (z={z_nf:.1f})")
        if widening:
            out["patterns"].append("apparent_loss_widening")
            out["evidence"].append(f"Apparent loss {al:.0f} kL/day vs baseline {al_med:.0f} (z={z_al:.1f})")
        if drift:
            out["patterns"].append("cusum_drift")
            out["evidence"].append(f"CUSUM drift on night flow since {onset} (S={cusum_max:.1f} >= 4)")
        if demand_any:
            out["patterns"].append("demand_surge")
            out["evidence"].append(f"Metered consumption {met_pct:+.0f}% and inflow {in_pct:+.0f}% together "
                                   f"-> demand surge (e.g. heat)")
        z_comb = 0.6 * max(z_nf, 0) + 0.4 * max(z_al, 0)
        score = float(np.clip((z_comb - 2) / 4, 0, 1))
        if demand and not uplift:
            score = min(score, 0.15)
        alts = []
        alts.append("Physical loss: supported" if uplift else "Physical loss: no night-flow evidence")
        alts.append("Demand surge: present (explains daytime inflow, not night minimum)"
                    if "demand_surge" in out["patterns"] and uplift else
                    ("Demand surge: likely sole cause" if demand else "Demand surge: ruled out (metered flat)"))
        alts.append("Billing artifact: ruled out (apparent loss positive)")
        out["alternatives"] = alts
        if uplift or widening:
            out["evidence"].append(f"Estimated excess loss band {band[0]}-{band[1]} kL/day "
                                   "(night-flow x24 vs apparent-loss estimators)")

    iso_res = _iforest(base, latest) if latest["inflow_kl"] is not None else None
    if iso_res:
        d["iforest_anomaly"], d["iforest_score"] = iso_res[0], round(iso_res[1], 3)
        if iso_res[0] and not billing:
            out["evidence"].append("IsolationForest (trained on this DMA's baseline days) also flags the latest day")

    conf = 0.85
    if n_generated > 0.8 * len(base):
        out["caveats"].append(f"Baseline is mostly generated history ({n_generated}/{len(base)} days, labelled)")
        conf -= 0.05
    age_h = (as_of - lt).total_seconds() / 3600
    if age_h > FRESH_HOURS:
        out["caveats"].append(f"Latest metrics are {age_h:.0f} h old")
        conf *= 0.6
    # flag overlays (Scenario C): keep last readings, lower confidence
    ov = db.q("SELECT * FROM flag_overlays WHERE dma_id=? AND applies_at<=? ORDER BY applies_at DESC LIMIT 1",
              (dma_id, as_of.isoformat().replace("+00:00", "Z")))
    if ov and ov[0]["applies_at"] >= latest["ts"]:
        oflags = set(ov[0]["flags"].split("|"))
        d["overlay_flags"], d["overlay_applies_at"] = sorted(oflags), ov[0]["applies_at"]
        if oflags & {"stale", "estimated", "interpolated"}:
            conf = min(conf * 0.5, 0.45)
            out["caveats"].append(f"Metrics flagged {'|'.join(sorted(oflags))} from {ov[0]['applies_at']}; "
                                  f"showing last known readings observed {latest['ts']}")
            d["stale"] = True
    if flags & {"stale", "estimated", "interpolated"}:
        conf = min(conf * 0.6, 0.5)
        out["caveats"].append(f"Latest reading flagged {'|'.join(sorted(flags))}")
    if billing:
        conf = min(conf, 0.6)
    out["score"], out["confidence"] = round(score, 3), round(conf, 3)
    return out


def run(dma_ids, as_of):
    return {d: analyse_dma(d, as_of) for d in dma_ids}
