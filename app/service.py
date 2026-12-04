"""Orchestration: run roles -> fusion -> rank -> crew plan -> explanations. Handles failures:
a failing or disabled role is skipped (fusion surfaces the gap); if fusion itself is down the fallback
ranker is used; if everything fails the last stored snapshot is served read-only."""
import json
import time
import traceback
from threading import Lock

from . import db
from .config import MODEL_VERSION, POLICY_VERSION
from .ingest import as_of as current_as_of, iso
from .intel import explain, fusion, hydraulic, impact, reports, temporal
from .logs import log_event
from .observability import DEGRADED_DMAS, FUSION_LAT, FUSION_RUNS, REVIEW_DMAS, ROLE_FAIL

_last_good = None
_version = 0          # bumped on every ingest / case change / role toggle
_cache = {"version": -1, "result": None}
_reports_cache = {"version": -1, "result": None}
_reports_lock = Lock()
_db_failure_simulated = False


def bump():
    global _version
    _version += 1


def get_enriched_reports():
    """Reuse detail-view enrichment for the current data version."""
    with _reports_lock:
        version = _version
        if _reports_cache["version"] != version:
            result = reports.enrich_all(current_as_of())
            _reports_cache.update(version=version, result=result)
        return _reports_cache["result"]


def role_enabled(name):
    return db.get_state(f"role_enabled:{name}", True)


def db_failure_simulated():
    return _db_failure_simulated


def simulate_db_failure(enabled):
    global _db_failure_simulated, _last_good
    if enabled and _last_good is None:
        _last_good = get_queue()
    _db_failure_simulated = enabled
    log_event("db_failure_simulation", enabled=enabled)


def _safe(name, fn, *a, **k):
    if not role_enabled(name):
        ROLE_FAIL.labels(role=name).inc()
        log_event("role_disabled", role=name)
        return None, "disabled by operator (resilience demo)"
    try:
        return fn(*a, **k), None
    except Exception as e:
        ROLE_FAIL.labels(role=name).inc()
        log_event("role_failed", role=name, error=repr(e), trace=traceback.format_exc()[-500:])
        return None, f"failed: {e!r}"


def fallback_rank(dmas, as_of, reason):
    """Simple transparent ranker: open work-order priority + age + raw report count. Always review_required."""
    pw = {"high": 3, "medium": 2, "low": 1}
    items = []
    for d in dmas:
        wos = db.q("SELECT * FROM work_orders WHERE dma_id=? AND status!='closed'", (d["dma_id"],))
        nrep = db.q("SELECT COUNT(*) n FROM citizen_reports WHERE dma_id_hint=? AND ts<=?",
                    (d["dma_id"], iso(as_of)))[0]["n"]
        s = sum(pw.get(w["priority_hint"], 1) for w in wos) * 10 + min(nrep, 10) * 2
        items.append({"dma_id": d["dma_id"], "dma_name": d["name"], "zone_code": d["zone_code"],
                      "lat": d["centroid_lat"], "lon": d["centroid_lon"], "priority": float(s), "signal": None,
                      "confidence": 0.3, "confidence_label": "low", "review_required": True, "degraded": True,
                      "rank_frozen_at": None, "patterns": [], "pattern_labels": ["Fallback ranker"],
                      "headline": "Fallback ranker (work orders + report counts)", "next_step_code": "monitor",
                      "next_step": "Manual review required - intelligence service unavailable",
                      "human_decides": ["Everything: model output unavailable"], "factors": {
                          "fallback": {"open_wo_points": s - min(nrep, 10) * 2, "report_points": min(nrep, 10) * 2}},
                      "evidence": [{"role": "fallback", "text": f"{len(wos)} open WO(s), {nrep} raw report(s)"}],
                      "caveats": [f"FALLBACK RANKER ACTIVE: {reason}"], "conflicts": [], "narrative": [],
                      "alternatives": [], "policy_trace": ["FALLBACK"], "policy_version": "fallback-1.0",
                      "suggested_crew": None, "crew_note": "Manual decision", "bangla_alert": None})
    return items


def compute_queue(store=True):
    global _last_good
    t0 = time.perf_counter()
    as_of = current_as_of()
    dmas = db.q("SELECT * FROM dma_master ORDER BY dma_id")
    ids = [d["dma_id"] for d in dmas]
    role_status = {}
    T, err = _safe("temporal", temporal.run, ids, as_of)
    role_status["temporal"] = err or "ok"
    H, err = _safe("hydraulic", hydraulic.run, ids, as_of, T)
    role_status["hydraulic"] = err or "ok"
    enriched = None
    try:
        enriched = reports.enrich_all(as_of) if role_enabled("reports") else None
    except Exception:
        enriched = None
    R, err = _safe("reports", reports.run, ids, as_of, enriched)
    role_status["reports"] = err or "ok"
    I, err = _safe("impact", impact.run, dmas, as_of, T or {})
    role_status["impact"] = err or "ok"

    mode = "fusion"
    if not role_enabled("fusion"):
        items, mode = fallback_rank(dmas, as_of, "fusion service disabled by operator"), "fallback"
        role_status["fusion"] = "disabled by operator (resilience demo)"
    else:
        try:
            items = []
            for d in dmas:
                roles = {"temporal": (T or {}).get(d["dma_id"]), "hydraulic": (H or {}).get(d["dma_id"]),
                         "reports": (R or {}).get(d["dma_id"]), "impact": (I or {}).get(d["dma_id"])}
                it = fusion.fuse(d, roles, as_of)
                it["_roles"] = roles
                items.append(it)
            role_status["fusion"] = "ok"
        except Exception as e:
            log_event("fusion_failed", error=repr(e), trace=traceback.format_exc()[-500:])
            items, mode = fallback_rank(dmas, as_of, f"fusion error {e!r}"), "fallback"
            role_status["fusion"] = f"failed: {e!r}"

    items.sort(key=lambda x: (-x["priority"], x["dma_id"]))
    for i, it in enumerate(items, start=1):
        it["rank"] = i
    if mode == "fusion":
        impact.plan_crews(items, as_of)
        for it in items:
            roles = it.pop("_roles")
            it["bangla_alert"] = explain.bangla_alert(it, roles)
            it["summary_en"] = explain.english_summary(it)
            it["role_details"] = {k: (v["data"] if v else None) for k, v in roles.items()}
    # cases linked to queue items
    open_cases = {c["dma_id"]: c for c in db.q("SELECT * FROM cases WHERE status NOT IN ('closed','resolved') "
                                               "ORDER BY created_at")}
    for it in items:
        c = open_cases.get(it["dma_id"])
        it["case"] = {"case_id": c["case_id"], "status": c["status"], "owner": c["owner"]} if c else None
    result = {"as_of": iso(as_of), "computed_at": db.now_iso(), "mode": mode, "policy_version": POLICY_VERSION,
              "model_version": MODEL_VERSION, "global_ingest_status": db.get_state("global_ingest_status", "ok"),
              "role_status": role_status, "stale_snapshot": False, "items": items}
    DEGRADED_DMAS.set(sum(1 for i in items if i.get("degraded")))
    REVIEW_DMAS.set(sum(1 for i in items if i.get("review_required")))
    FUSION_RUNS.labels(mode=mode).inc()
    FUSION_LAT.observe(time.perf_counter() - t0)
    if store:
        db.ex("INSERT INTO snapshots (computed_at, as_of, policy_version, payload) VALUES (?,?,?,?)",
              (result["computed_at"], result["as_of"], POLICY_VERSION, json.dumps(result, ensure_ascii=False)))
        log_event("fusion_run", mode=mode, as_of=result["as_of"],
                  top=[(i["dma_id"], i["priority"], i["confidence"]) for i in items[:3]],
                  review_required=sum(1 for i in items if i["review_required"]), role_status=role_status)
    _last_good = result
    return result


def _read_only_snapshot(snapshot, reason):
    return {**snapshot, "stale_snapshot": True, "mode": "read_only_snapshot",
            "snapshot_reason": reason}


def get_queue():
    """Never leave the operator with a blank screen: fall back to the last good / stored snapshot."""
    if _db_failure_simulated:
        return _read_only_snapshot(_last_good, "database unavailable (simulated)")
    try:
        if _cache["version"] == _version and _cache["result"] is not None:
            return _cache["result"]
        v = _version
        res = compute_queue(store=True)
        _cache.update(version=v, result=res)
        return res
    except Exception as e:
        log_event("queue_failed_serving_snapshot", error=repr(e))
        snap = _last_good
        if snap is None:
            rows = db.q("SELECT payload FROM snapshots ORDER BY id DESC LIMIT 1")
            snap = json.loads(rows[0]["payload"]) if rows else None
        if snap is None:
            raise
        return _read_only_snapshot(snap, f"live computation failed: {e!r}")
