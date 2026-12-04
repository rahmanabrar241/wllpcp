"""Role 4 - Impact ranker (multi-criteria, constrained).
impact = 0.40 * critical-site exposure + 0.25 * population + 0.35 * estimated loss volume.
Crew planner: greedy constrained assignment of ranked field work to crews that are available, on shift,
of the right type, and under max_jobs_per_shift. It only SUGGESTS; a human assigns."""
import math

from .. import db
from ..config import CRITICAL_RADIUS_M
from ..ingest import parse_ts
from .reports import _haversine

SITE_W = {"hospital": 1.0, "clinic": 0.8, "school": 0.6, "other": 0.3}


def analyse_dma(dma, temporal):
    out = {"role": "impact", "available": True, "score": 0.0, "confidence": 0.8, "patterns": [],
           "evidence": [], "caveats": [], "data": {}}
    sites = []
    for s in db.q("SELECT * FROM critical_sites"):
        dist = _haversine(dma["centroid_lat"], dma["centroid_lon"], s["lat"], s["lon"])
        if s["dma_id"] == dma["dma_id"] or dist <= CRITICAL_RADIUS_M:
            sites.append({**s, "distance_m": round(dist)})
    sites.sort(key=lambda s: (-SITE_W.get(s["site_type"], 0.3), s["distance_m"]))
    crit = 1 - math.prod(1 - SITE_W.get(s["site_type"], 0.3) * (1.0 if s["distance_m"] <= CRITICAL_RADIUS_M else 0.6)
                         for s in sites) if sites else 0.0
    pop = min(1.0, (dma["population_est"] or 0) / 60000)
    band = (temporal or {}).get("data", {}).get("nrw_band_kl_day") or [0, 0]
    is_artifact = "billing_artifact" in (temporal or {}).get("patterns", [])
    loss = 0.0 if is_artifact else min(1.0, (sum(band) / 2) / 150)
    out["score"] = round(0.40 * crit + 0.25 * pop + 0.35 * loss, 3)
    out["data"] = {"critical_sites": sites, "critical_exposure": round(crit, 3), "population": dma["population_est"],
                   "loss_component": round(loss, 3), "nrw_band_kl_day": band}
    for s in sites[:3]:
        out["evidence"].append(f"{s['site_type'].title()} '{s['name']}' {s['distance_m']} m from DMA centre")
    out["evidence"].append(f"Population ~{dma['population_est']:,}")
    if sum(band) > 0 and not is_artifact:
        out["evidence"].append(f"Estimated NRW band {band[0]}-{band[1]} kL/day")
    return out


def run(dmas, as_of, temporal):
    return {d["dma_id"]: analyse_dma(d, temporal.get(d["dma_id"])) for d in dmas}


STEP_CREW = {"acoustic_verify": "acoustic_survey", "pressure_check": "pressure_survey",
             "billing_review": "meter_audit", "verify_reports": "acoustic_survey"}


def crew_violations(crew, needed_type, as_of, active_load):
    """Report crew constraints that an operator can override."""
    violations = []
    if needed_type is not None and crew["crew_type"] != needed_type:
        violations.append(f"wrong crew type: needs {needed_type}, got {crew['crew_type']}")
    if not parse_ts(crew["shift_start"]) <= as_of <= parse_ts(crew["shift_end"]):
        violations.append(f"off shift: {crew['shift_start']} to {crew['shift_end']}")
    capacity = crew["max_jobs_per_shift"] or 1
    if active_load >= capacity:
        violations.append(f"crew capacity reached: {active_load}/{capacity} active jobs")
    return violations


def plan_crews(items, as_of):
    """items are ranked queue items with 'next_step_code'. Mutates items with crew suggestion."""
    crews = db.q("SELECT * FROM crews")
    load = {c["crew_id"]: 0 for c in crews}
    busy_cases = db.q("SELECT assigned_crew FROM cases WHERE status IN ('assigned','acknowledged','in_progress') "
                      "AND assigned_crew IS NOT NULL")
    for b in busy_cases:
        if b["assigned_crew"] in load:
            load[b["assigned_crew"]] += 1
    for it in items:
        need = STEP_CREW.get(it["next_step_code"])
        it["suggested_crew"], it["crew_note"] = None, None
        if not need:
            it["crew_note"] = "No field crew needed"
            continue
        on_shift = [c for c in crews if c["status"] == "available"
                    and not crew_violations(c, need, as_of, load[c["crew_id"]])]
        if on_shift:
            zone = it["dma_id"].split("-")[1]
            on_shift.sort(key=lambda c: (c["base_zone_code"] != zone, load[c["crew_id"]]))
            c = on_shift[0]
            load[c["crew_id"]] += 1
            it["suggested_crew"] = c["crew_id"]
            it["crew_note"] = (f"Suggest {c['crew_id']} ({c['crew_name']}), job {load[c['crew_id']]}/"
                               f"{c['max_jobs_per_shift']} this shift - human must confirm")
        else:
            others = [c for c in crews if c["crew_type"] == need]
            nxt = min((c for c in others if c["status"] != "busy"), key=lambda c: c["shift_start"], default=None)
            it["crew_note"] = (f"No {need} crew free now (capacity used or off shift)"
                               + (f"; next: {nxt['crew_id']} {nxt['shift']} shift" if nxt else ""))
    return items
