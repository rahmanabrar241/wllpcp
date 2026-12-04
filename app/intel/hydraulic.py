"""Role 2 - Hydraulic / stress.
Hybrid rules: pressure events (severity, low kPa, recency decay, ongoing), open work-order age and SLA,
and pressure-vs-demand context. Confidence comes from the pressure feed status (live / stale / offline)."""
import math

from .. import db
from ..ingest import parse_ts

SEV_W = {"low": 0.3, "medium": 0.6, "high": 1.0}
WO_TYPE_W = {"suspected_leak": 1.0, "pressure_survey": 0.7, "meter_audit": 0.3, "illegal_connection_review": 0.3}
FEED_CONF = {"live": 0.85, "stale": 0.4, "offline": 0.25}
LOW_KPA = 170.0


def analyse_dma(dma_id, as_of, demand_surge=False):
    out = {"role": "hydraulic", "available": True, "score": 0.0, "confidence": 0.3, "patterns": [],
           "evidence": [], "caveats": [], "data": {}}
    asof_s = as_of.isoformat().replace("+00:00", "Z")
    events = db.q("SELECT * FROM pressure_events WHERE dma_id=? AND ts_start<=?", (dma_id, asof_s))
    ev_score, ev_best = 0.0, None
    for e in events:
        ongoing = not e["ts_end"]
        end = as_of if ongoing else parse_ts(e["ts_end"])
        hours_since = max(0.0, (as_of - end).total_seconds() / 3600)
        decay = 1.0 if ongoing else math.exp(-hours_since / 48)
        kpa_term = max(0.0, min(1.0, (LOW_KPA - (e["pressure_kpa"] or LOW_KPA)) / 50))
        s = (0.6 * SEV_W.get(e["severity"], 0.3) + 0.4 * kpa_term) * decay
        if s > ev_score:
            ev_score, ev_best = s, (e, ongoing, hours_since)
    if ev_best:
        e, ongoing, hs = ev_best
        state = "ongoing" if ongoing else f"ended {hs:.0f} h ago"
        out["evidence"].append(f"Pressure event {e['event_id']} {e['severity']} at {e['pressure_kpa']:.0f} kPa "
                               f"({state})")
        out["patterns"].append("pressure_drop")
        if demand_surge:
            out["caveats"].append("Pressure drop coincides with a demand surge: part of the drop may be demand")
            ev_score *= 0.8

    wos = db.q("SELECT * FROM work_orders WHERE dma_id=? AND status NOT IN ('closed')", (dma_id,))
    wo_score, wo_best = 0.0, None
    for w in wos:
        age_d = (as_of - parse_ts(w["opened_at"])).total_seconds() / 86400
        s = min(1.0, age_d / 14) * WO_TYPE_W.get(w["type"], 0.3)
        sla = w["sla_hours_remaining"]
        if sla is not None and sla <= 48:
            s = min(1.0, s + 0.15)
        if s > wo_score:
            wo_score, wo_best = s, (w, age_d)
    if wo_best:
        w, age_d = wo_best
        label = "connection review (not a finding)" if w["type"] == "illegal_connection_review" else w["type"]
        out["evidence"].append(f"{w['wo_id']} {label} open {age_d:.0f} d, SLA {w['sla_hours_remaining']:.0f} h "
                               f"remaining, owner {w['assignee_role'] or 'UNASSIGNED'}")
        if age_d >= 7:
            out["patterns"].append("aged_work_order")
    out["data"].update({"event_score": round(ev_score, 3), "wo_score": round(wo_score, 3),
                        "open_work_orders": [w["wo_id"] for w in wos]})
    out["score"] = round(0.55 * ev_score + 0.45 * wo_score, 3)

    sensors = db.q("SELECT * FROM sensor_status WHERE dma_id=?", (dma_id,))
    if sensors:
        s = sensors[0]
        out["confidence"] = FEED_CONF.get(s["feed_status"], 0.3)
        out["data"].update({"feed_status": s["feed_status"], "last_live_at": s["last_live_at"],
                            "sensor_id": s["sensor_id"]})
        if s["feed_status"] != "live":
            mins = (as_of - parse_ts(s["last_live_at"])).total_seconds() / 60
            out["data"]["feed_delay_min"] = round(mins)
            out["caveats"].append(f"Pressure feed {s['sensor_id']} {s['feed_status']} since {s['last_live_at']} "
                                  f"({mins:.0f} min); hydraulic inputs frozen at last live reading")
    else:
        out["data"]["feed_status"] = "none"
        out["caveats"].append("No pressure telemetry for this DMA")
        out["confidence"] = 0.3 if wos else 0.2
    return out


def run(dma_ids, as_of, temporal=None):
    temporal = temporal or {}
    return {d: analyse_dma(d, as_of, "demand_surge" in temporal.get(d, {}).get("patterns", []))
            for d in dma_ids}
