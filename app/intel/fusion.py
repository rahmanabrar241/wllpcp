"""Fusion policy layer (policy_version in config). Combines role outputs, resolves conflicts, emits
priority, confidence, review_required, next step, caveats and a policy trace (which rules fired).

signal     = sum(w_r * c_r * s_r) / sum(w_r * c_r)      over AVAILABLE signal roles (temporal, hydraulic, reports)
priority   = 100 * signal * (0.6 + 0.4 * impact)
confidence = sum(w_r * c_r) / sum(w_r), then rule adjustments and caps
Rules:
  R1 billing artifact       -> desk review, not a leak; no field dispatch
  R2 reports up, SCADA flat -> verification-first, hydraulic confidence x0.5, confidence -0.15, review_required
  R3 silent loss            -> loss signal without complaints (noted, no penalty)
  R4 agreement              -> >=2 roles strong -> confidence +0.10 (max 0.90)
  R5 stale / offline data   -> degraded mode, confidence cap 0.50 / 0.35, rank inputs frozen, review_required
  R6 role unavailable       -> fuse remaining roles, surface the gap, confidence x0.8, review_required
  R7 multi-cause            -> night-flow uplift + demand surge narrative
  R8 recently repaired      -> WO closed (leak_repaired) < 72 h and metrics normal -> monitor, priority x0.5
  R9 low confidence         -> confidence < 0.5 -> review_required (no auto-dispatch exists at all)
  R10 verification-first    -> next step verify_reports -> review_required, confidence cap 0.60
                               (trace entry only when it changes review or confidence)
  R11 flood needs verification -> step would be monitor but reports show report_flood -> verify_reports
                               (priority unchanged; R10 then adds review + confidence cap)"""
from .. import db
from ..config import POLICY_VERSION, ROLE_WEIGHTS
from ..ingest import parse_ts

PATTERN_LABEL = {
    "night_flow_uplift": "Night-flow uplift", "apparent_loss_widening": "Apparent-loss widening",
    "cusum_drift": "Sustained drift (CUSUM)", "demand_surge": "Demand surge",
    "billing_artifact": "Suspected billing/meter artifact", "report_cluster": "Citizen report cluster",
    "report_flood": "Report flood (duplicates/viral)", "visible_leak_reported": "Visible leak reported",
    "pressure_drop": "Pressure drop", "aged_work_order": "Aged open work order",
    "recently_repaired_monitoring": "Recently repaired - monitoring",
}
NEXT_STEP = {
    "acoustic_verify": "Acoustic crew: verify suspected leak on site before any excavation",
    "verify_reports": "Verification-first: call back reporters / quick site check before committing a crew",
    "billing_review": "NRW analyst: review billing batch and meter data - no field dispatch",
    "pressure_check": "Pressure survey: check zone pressure and valves (read-only, no valve control)",
    "monitor": "Monitor: no action beyond watching the next readings",
}
HUMAN_DECIDES = {
    "acoustic_verify": ["Whether to send the suggested crew now", "Whether acoustic findings justify excavation"],
    "verify_reports": ["Whether reports are credible after call-back", "Whether to escalate to an acoustic survey"],
    "billing_review": ["Whether the billing batch explains the spike", "Whether a meter audit is needed"],
    "pressure_check": ["Whether the pressure issue needs a field visit"],
    "monitor": ["Whether to keep the case open"],
}


def _conf_label(c):
    return "high" if c >= 0.75 else ("medium" if c >= 0.5 else "low")


def fuse(dma, roles, as_of):
    t, h, r, imp = (roles.get(k) for k in ("temporal", "hydraulic", "reports", "impact"))
    trace, caveats, conflicts, narrative = [], [], [], []
    review = False
    conf_adj = {k: (v["confidence"] if v else 0.0) for k, v in (("temporal", t), ("hydraulic", h), ("reports", r))}
    score = {k: (v["score"] if v else 0.0) for k, v in (("temporal", t), ("hydraulic", h), ("reports", r))}
    avail = {k: v is not None and v.get("available", True) for k, v in
             (("temporal", t), ("hydraulic", h), ("reports", r))}
    tp = set(t["patterns"]) if t else set()
    patterns = []
    for v in (t, h, r):
        if v:
            patterns += [p for p in v["patterns"] if p not in patterns]

    # R6 role unavailable
    missing = [k for k, ok in avail.items() if not ok] + ([] if imp else ["impact"])
    if missing:
        trace.append("R6_role_unavailable")
        caveats.append(f"Role(s) unavailable: {', '.join(missing)} - fused remaining roles")
        review = True

    # R1 billing artifact
    if "billing_artifact" in tp:
        trace.append("R1_billing_artifact")
        narrative.append("Consumption spike carries the billing-artifact signature (metered up, inflow flat): "
                         "treated as a data artifact, not physical loss.")
        review = True

    # R2 reports up while SCADA/metrics flat
    report_driven = avail["reports"] and score["reports"] >= 0.45 and score["temporal"] < 0.3 \
        and score["hydraulic"] < 0.4
    if report_driven:
        trace.append("R2_reports_vs_flat_scada")
        conf_adj["hydraulic"] *= 0.5
        conflicts.append("Citizen reports are elevated while DMA metrics stay flat - signals disagree")
        narrative.append("Report-driven suspicion only; metering does not confirm loss. Verify first.")
        review = True

    # R3 silent loss
    if score["temporal"] >= 0.5 and score["reports"] < 0.2:
        trace.append("R3_silent_loss")
        narrative.append("Loss signal without matching complaints (common for night-time leaks).")

    # R7 multi-cause
    if {"night_flow_uplift", "demand_surge"} <= tp:
        trace.append("R7_multi_cause")
        narrative.append("Multi-cause: a demand surge explains part of the daytime inflow rise, but not the "
                         "elevated night-time minimum, which still points to physical loss.")

    W = {k: ROLE_WEIGHTS[k] for k in ROLE_WEIGHTS if avail[k]}
    denom = sum(W[k] * conf_adj[k] for k in W) or 1e-9
    signal = sum(W[k] * conf_adj[k] * score[k] for k in W) / denom
    impact = imp["score"] if imp else 0.5
    priority = 100 * signal * (0.6 + 0.4 * impact)
    conf = sum(W[k] * conf_adj[k] for k in W) / (sum(W.values()) or 1)
    if missing:
        conf *= 0.8
    if report_driven:
        conf -= 0.15

    # R4 agreement
    strong = [k for k in W if score[k] >= 0.5 and conf_adj[k] >= 0.4]
    if len(strong) >= 2:
        trace.append("R4_agreement")
        conf = min(0.9, conf + 0.10)
        narrative.append(f"Independent roles agree ({', '.join(strong)}).")

    # R8 recently repaired
    recent_fix = [w for w in db.q("SELECT * FROM work_orders WHERE dma_id=? AND status='closed'", (dma["dma_id"],))
                  if w["closed_at"] and (as_of - parse_ts(w["closed_at"])).total_seconds() <= 72 * 3600
                  and (w["resolution_code"] or "").startswith("leak")]
    if recent_fix and score["temporal"] < 0.3:
        trace.append("R8_recently_repaired")
        priority *= 0.5
        patterns.insert(0, "recently_repaired_monitoring")
        narrative.append(f"{recent_fix[0]['wo_id']} closed ({recent_fix[0]['resolution_code']}) and night flow is "
                         "back near baseline - monitoring only.")

    # R5 stale / offline data
    feed = (h or {}).get("data", {}).get("feed_status")
    stale_metrics = (t or {}).get("data", {}).get("stale", False)
    degraded, frozen_at = False, None
    if feed in ("stale", "offline") or stale_metrics:
        trace.append("R5_stale_data")
        degraded, review = True, True
        cap = 0.35 if feed == "offline" else 0.5
        conf = min(conf, cap)
        frozen_at = (h or {}).get("data", {}).get("last_live_at") or (t or {}).get("data", {}).get("latest_ts")
        caveats.append(f"DEGRADED: {'pressure feed ' + feed if feed in ('stale', 'offline') else 'metrics stale'}"
                       f" - rank inputs frozen at {frozen_at}; confidence capped at {cap:.2f}")


    # next step
    if "billing_artifact" in tp and score["temporal"] < 0.5:
        step = "billing_review"
    elif "R8_recently_repaired" in trace:
        step = "monitor"
    elif report_driven:
        step = "verify_reports"
    elif score["temporal"] >= 0.5:
        step = "acoustic_verify"
    elif score["hydraulic"] >= 0.5:
        step = "pressure_check"
    elif score["reports"] >= 0.3:
        step = "verify_reports"
    else:
        step = "monitor"

    # R11 flood needs verification: a detected report flood is never left at 'monitor' (priority unchanged)
    if step == "monitor" and "report_flood" in ((r or {}).get("patterns") or []):
        step = "verify_reports"
        trace.append("R11_flood_needs_verification")

    # R10 verification-first: a reports-led next step always needs human review, confidence capped
    if step == "verify_reports" and (not review or conf > 0.60):
        trace.append("R10_verify_first_cap")
        review = True
        conf = min(conf, 0.60)
    conf = max(0.05, min(conf, 0.95))
    if conf < 0.5:
        if step != "monitor" or priority >= 10:
            trace.append("R9_low_confidence")
            review = True
        else:
            caveats.append("Low data coverage: absence of signal is not proof of no loss")
    step_text = NEXT_STEP[step]
    if degraded and step != "monitor":
        step_text = "PROVISIONAL (data degraded): " + step_text + "; also restore/verify the stale feed"

    for v in (t, h, r, imp):
        if v:
            caveats += [c for c in v["caveats"] if c not in caveats]
    evidence = []
    for v in (t, h, r, imp):
        if v:
            evidence += [{"role": v["role"], "text": e} for e in v["evidence"]]
    shown = [PATTERN_LABEL.get(p, p) for p in patterns if p not in ("aged_work_order",)] or ["No unusual pattern"]
    factors = {k: {"score": round(score[k], 3), "confidence": round(conf_adj[k], 3), "weight": ROLE_WEIGHTS[k],
                   "available": avail[k],
                   "contribution": round(100 * ROLE_WEIGHTS[k] * conf_adj[k] * score[k] / denom * (0.6 + 0.4 * impact), 1)
                   if avail[k] else 0.0} for k in ROLE_WEIGHTS}
    factors["impact"] = {"score": round(impact, 3), "multiplier": round(0.6 + 0.4 * impact, 3),
                         "available": imp is not None}
    return {
        "dma_id": dma["dma_id"], "dma_name": dma["name"], "zone_code": dma["zone_code"],
        "lat": dma["centroid_lat"], "lon": dma["centroid_lon"],
        "priority": round(priority, 1), "signal": round(signal, 3),
        "confidence": round(conf, 3), "confidence_label": _conf_label(conf),
        "review_required": review, "degraded": degraded, "rank_frozen_at": frozen_at,
        "patterns": patterns, "pattern_labels": shown, "headline": " + ".join(shown[:3]),
        "next_step_code": step, "next_step": step_text, "human_decides": HUMAN_DECIDES[step],
        "factors": factors, "evidence": evidence, "caveats": caveats, "conflicts": conflicts,
        "narrative": narrative, "alternatives": (t or {}).get("alternatives", []),
        "policy_trace": trace, "policy_version": POLICY_VERSION,
    }
