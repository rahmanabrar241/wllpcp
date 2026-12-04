"""FastAPI backend: ingest, prioritisation queue, DMA detail, cases + audit, health, metrics, resilience admin."""
import csv
import io
import json
import time
import uuid

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from . import cases, db, ingest, service
from .config import MODEL_VERSION, POLICY_VERSION, ROLE_NAMES
from .logs import get_logger, log_event
from .observability import HTTP_LAT, HTTP_REQ

app = FastAPI(title="Water Loss & Leak Prioritization Command Platform", version="1.0")
START = time.time()


@app.on_event("startup")
def startup():
    get_logger()
    if not db.q("SELECT 1 FROM dma_master LIMIT 1"):
        ingest.load_baseline()
    log_event("api_started", policy_version=POLICY_VERSION, model_version=MODEL_VERSION)


@app.middleware("http")
async def observe(request: Request, call_next):
    rid = request.headers.get("x-request-id", uuid.uuid4().hex[:12])
    t0 = time.perf_counter()
    try:
        resp = await call_next(request)
    except Exception as e:
        log_event("http_error", path=request.url.path, error=repr(e), request_id=rid)
        resp = JSONResponse({"detail": "internal error", "request_id": rid}, status_code=500)
    dt = time.perf_counter() - t0
    route = request.scope.get("route")
    path = route.path if route else request.url.path
    HTTP_REQ.labels(request.method, path, str(resp.status_code)).inc()
    HTTP_LAT.labels(path).observe(dt)
    resp.headers["x-request-id"] = rid
    resp.headers["x-policy-version"] = POLICY_VERSION
    if path not in ("/", "/metrics", "/health"):
        log_event("http", method=request.method, path=request.url.path, status=resp.status_code,
                  ms=round(dt * 1000, 1), request_id=rid)
    return resp


# ---------------- health / metrics ----------------

@app.get("/", include_in_schema=False)
def root():
    """Browsers opening the API base URL land on the interactive docs."""
    return RedirectResponse("/docs")


@app.get("/health")
def health():
    status = {"status": "ok", "uptime_s": round(time.time() - START), "policy_version": POLICY_VERSION,
              "model_version": MODEL_VERSION}
    if service.db_failure_simulated():
        snapshot = service.get_queue()
        return {**status, "db": "simulated_failure", "status": "degraded",
                "as_of": snapshot["as_of"], "global_ingest_status": snapshot["global_ingest_status"],
                "roles": {}, "sensors": [], "last_ingest_at": None, "rejections_total": None}
    try:
        db.q("SELECT 1")
        status["db"] = "ok"
    except Exception as e:
        status.update(db=f"error {e!r}", status="degraded")
    status["roles"] = {r: ("enabled" if service.role_enabled(r) else "DISABLED") for r in ROLE_NAMES + ["fusion"]}
    status["global_ingest_status"] = db.get_state("global_ingest_status", "ok")
    status["as_of"] = ingest.iso(ingest.as_of())
    sensors = db.q("SELECT sensor_id, dma_id, feed_status, last_live_at FROM sensor_status")
    status["sensors"] = sensors
    last = db.q("SELECT MAX(ingested_at) m FROM dma_metrics")[0]["m"]
    status["last_ingest_at"] = last
    status["rejections_total"] = db.q("SELECT COUNT(*) n FROM rejections")[0]["n"]
    if any(v == "DISABLED" for v in status["roles"].values()) or status["global_ingest_status"] != "ok":
        status["status"] = "degraded"
    return status


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ---------------- prioritisation ----------------

def _strip(item, full):
    if full:
        return item
    keep = ("rank", "dma_id", "dma_name", "zone_code", "lat", "lon", "priority", "confidence", "confidence_label",
            "review_required", "degraded", "rank_frozen_at", "headline", "pattern_labels", "next_step",
            "next_step_code", "suggested_crew", "crew_note", "factors", "case", "policy_version")
    return {k: item.get(k) for k in keep}


@app.get("/queue")
def queue(full: bool = False, limit: int = 50):
    try:
        q = service.get_queue()
    except Exception as e:
        raise HTTPException(503, f"queue unavailable and no snapshot: {e!r}")
    return {**{k: v for k, v in q.items() if k != "items"}, "items": [_strip(i, full) for i in q["items"][:limit]]}


@app.get("/dma/{dma_id}")
def dma_detail(dma_id: str):
    q = service.get_queue()
    item = next((i for i in q["items"] if i["dma_id"] == dma_id), None)
    if not item:
        raise HTTPException(404, "unknown DMA")
    metrics = db.q("SELECT dma_id, ts, metered_consumption_kl, night_flow_kl_h, inflow_kl, data_quality_flags, "
                   "source FROM dma_metrics WHERE dma_id=? ORDER BY ts", (dma_id,))
    reps = [{key: value for key, value in r.items() if key != "norm"}
            for r in service.get_enriched_reports() if r["dma_id"] == dma_id or r["dma_id_hint"] == dma_id]
    overlays = db.q("SELECT * FROM flag_overlays WHERE dma_id=? ORDER BY applies_at", (dma_id,))
    wos = db.q("SELECT * FROM work_orders WHERE dma_id=?", (dma_id,))
    return {"item": item, "metrics": metrics, "reports": reps, "overlays": overlays, "work_orders": wos,
            "as_of": q["as_of"], "mode": q["mode"]}


@app.get("/reports/review")
def reports_needing_review():
    from .intel.reports import enrich_all
    out = []
    for r in enrich_all(ingest.as_of()):
        if r["needs_review"] or r["language_corrected"]:
            r.pop("norm", None)
            out.append(r)
    return out


@app.get("/geo/boundaries")
def boundaries():
    p = ingest.DATA_PACK / "samples" / "dma_boundaries.geojson"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"type": "FeatureCollection", "features": []}


@app.get("/reference/{table}")
def reference(table: str):
    if table not in ("crews", "critical_sites", "dma_master", "work_orders", "landmark_gazetteer", "sensor_status"):
        raise HTTPException(404)
    return db.q(f"SELECT * FROM {table}")


# ---------------- ingest ----------------

def require_writable_db():
    if service.db_failure_simulated():
        raise HTTPException(503, "read-only: database unavailable (simulated)")


@app.post("/ingest/{kind}", dependencies=[Depends(require_writable_db)])
async def ingest_csv(kind: str, request: Request, source: str = "api_upload"):
    body = (await request.body()).decode("utf-8", errors="replace")
    if len(body) > 5_000_000:
        raise HTTPException(413, "payload too large")
    try:
        if kind == "pressure_feed_status":
            res = ingest.ingest_pressure_feed_status(json.loads(body), source)
        elif kind == "work_order_update":
            res = ingest.ingest_work_order_update(json.loads(body), source)
        else:
            res = ingest.ingest_csv_text(kind, body, source)
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(400, str(e))
    service.bump()
    return res


@app.post("/scenario/{letter}", dependencies=[Depends(require_writable_db)])
def scenario(letter: str):
    if letter.upper() not in ingest.SCENARIOS:
        raise HTTPException(404, "scenario must be A-E")
    res = ingest.replay_scenario(letter)
    service.bump()
    return res


@app.post("/admin/reset", dependencies=[Depends(require_writable_db)])
def reset():
    res = ingest.load_baseline()
    service.bump()
    return {"reset": True, "results": res}


@app.post("/admin/holdout", dependencies=[Depends(require_writable_db)])
def holdout():
    res = ingest.apply_holdout()
    service.bump()
    return res


@app.post("/admin/simulate/db_failure")
def toggle_db_failure(enabled: bool):
    try:
        service.simulate_db_failure(enabled)
    except Exception as e:
        raise HTTPException(503, f"queue unavailable and no snapshot: {e!r}") from e
    return {"enabled": enabled}


@app.post("/admin/roles/{role}", dependencies=[Depends(require_writable_db)])
def toggle_role(role: str, enabled: bool):
    if role not in ROLE_NAMES + ["fusion"]:
        raise HTTPException(404, "unknown role")
    db.set_state(f"role_enabled:{role}", enabled)
    db.audit("system", role, "role_toggled", "operator", details={"enabled": enabled})
    log_event("role_toggled", role=role, enabled=enabled)
    service.bump()
    return {"role": role, "enabled": enabled}


@app.get("/rejections")
def rejections():
    return db.q("SELECT * FROM rejections ORDER BY id DESC LIMIT 200")


# ---------------- cases ----------------

class CaseCreate(BaseModel):
    dma_id: str = Field(pattern=r"^DMA-[A-Z]{3}-[0-9]{3}$")
    actor: str = Field(min_length=2, max_length=80)
    title: str | None = Field(default=None, max_length=200)


class CaseTransition(BaseModel):
    to_status: str
    actor: str = Field(min_length=2, max_length=80)
    owner: str | None = Field(default=None, max_length=80)
    crew_id: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=1000)
    review_ack: bool = False
    override_reason: str | None = Field(default=None, max_length=300)


@app.get("/cases")
def list_cases():
    return cases.list_cases()


@app.get("/cases/{case_id}")
def get_case(case_id: str):
    c = cases.get_case(case_id)
    if not c:
        raise HTTPException(404)
    return c


@app.post("/cases", dependencies=[Depends(require_writable_db)])
def create_case(body: CaseCreate):
    item = next((i for i in service.get_queue()["items"] if i["dma_id"] == body.dma_id), None)
    if item is None:
        raise HTTPException(404, "unknown DMA")
    try:
        return cases.create_case(body.dma_id, body.actor, item, body.title)
    except cases.CaseError as e:
        raise HTTPException(409, str(e)) from e


@app.post("/cases/{case_id}/transition", dependencies=[Depends(require_writable_db)])
def case_transition(case_id: str, body: CaseTransition):
    try:
        return cases.transition(case_id, body.to_status, body.actor, body.owner, body.crew_id, body.note,
                                body.review_ack, override_reason=body.override_reason)
    except cases.CaseError as e:
        raise HTTPException(409, str(e))


@app.get("/audit")
def audit(entity_id: str | None = None, limit: int = 300):
    if entity_id:
        return db.q("SELECT * FROM audit_log WHERE entity_id=? ORDER BY ts, id", (entity_id,))
    return db.q("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))


@app.get("/audit/export.csv")
def audit_export():
    rows = db.q("SELECT * FROM audit_log ORDER BY id")
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=audit_export.csv"})
