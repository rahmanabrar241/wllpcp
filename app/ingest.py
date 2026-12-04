"""Ingest: CSV/JSON -> type coercion -> JSON-schema validation -> referential checks -> DB.
Invalid rows are rejected, stored in `rejections` and logged. Nothing invalid reaches the intelligence roles."""
import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from . import db
from .config import DATA_PACK
from .logs import log_event

SCHEMA_DIRS = [DATA_PACK / "schemas", Path(__file__).parent / "schemas"]

TABLE_KEYS = {
    "dma_master": "dma_master", "dma_metrics": "dma_metrics", "citizen_reports": "citizen_reports",
    "work_orders": "work_orders", "pressure_events": "pressure_events", "critical_sites": "critical_sites",
    "crews": "crews", "landmark_gazetteer": "landmark_gazetteer",
}
BASELINE_ORDER = ["dma_master", "landmark_gazetteer", "critical_sites", "crews", "dma_metrics",
                  "citizen_reports", "work_orders", "pressure_events"]

_fc = FormatChecker()


@_fc.checks("date-time", raises=ValueError)
def _is_datetime(value):
    if not isinstance(value, str):
        return True
    parse_ts(value)
    return True


def parse_ts(s):
    if s is None:
        return None
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("timestamp must carry a timezone (UTC Z)")
    return d.astimezone(timezone.utc)


def iso(d):
    return d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


_schemas = {}


def load_schema(kind):
    if kind not in _schemas:
        for d in SCHEMA_DIRS:
            p = d / f"{kind}.schema.json"
            if p.exists():
                _schemas[kind] = json.loads(p.read_text(encoding="utf-8"))
                break
        else:
            raise FileNotFoundError(f"schema for {kind} not found")
    return _schemas[kind]


def _types(prop):
    t = prop.get("type")
    if t is None:
        return []
    return t if isinstance(t, list) else [t]


def coerce_row(kind, raw: dict):
    """CSV strings -> schema types. Empty strings and the literal 'null' become None.
    Values that cannot be converted are left as strings so the schema rejects them."""
    props = load_schema(kind).get("properties", {})
    required = set(load_schema(kind).get("required", []))
    out = {}
    for k, v in raw.items():
        if k is None:
            continue
        k = k.strip()
        if k not in props:
            continue  # extra columns (e.g. notes_for_team_validation) are ignored
        v = v.strip() if isinstance(v, str) else v
        if v is None or v == "" or (isinstance(v, str) and v.lower() == "null"):
            if "null" in _types(props[k]) or k in required:
                out[k] = None
            continue
        ts = _types(props[k])
        if "array" in ts:
            out[k] = [t.strip() for t in str(v).split("|") if t.strip()]
        elif "integer" in ts:
            try:
                f = float(v)
                out[k] = int(f) if f.is_integer() else v
            except ValueError:
                out[k] = v
        elif "number" in ts:
            try:
                out[k] = float(v)
            except ValueError:
                out[k] = v
        else:
            out[k] = v
    return out


def validate(kind, row, known_dmas=None):
    errors = [f"{'/'.join(map(str, e.path)) or 'row'}: {e.message}"
              for e in Draft202012Validator(load_schema(kind), format_checker=_fc).iter_errors(row)]
    if known_dmas is not None and kind not in ("dma_master",):
        d = row.get("dma_id")
        if isinstance(d, str) and d not in known_dmas:
            errors.append(f"dma_id: '{d}' not in dma_master")
    if kind == "dma_metrics" and not errors:
        nf, inflow = row.get("night_flow_kl_h"), row.get("inflow_kl")
        if nf is not None and inflow is not None and inflow > 0 and nf >= inflow / 24:
            # README convention says this never happens; accept but warn (do not lose data)
            log_event("ingest_warning", kind=kind, dma_id=row.get("dma_id"), ts=row.get("ts"),
                      warning="night_flow_kl_h >= inflow_kl/24")
    return errors


def known_dmas():
    return {r["dma_id"] for r in db.q("SELECT dma_id FROM dma_master")} or None


def _store(kind, row, source):
    ts_now = db.now_iso()
    if kind == "dma_metrics":
        db.upsert("dma_metrics", {
            "dma_id": row["dma_id"], "ts": iso(parse_ts(row["ts"])),
            "metered_consumption_kl": row.get("metered_consumption_kl"),
            "night_flow_kl_h": row.get("night_flow_kl_h"), "inflow_kl": row.get("inflow_kl"),
            "data_quality_flags": "|".join(row.get("data_quality_flags") or ["ok"]),
            "ground_truth_tag": row.get("ground_truth_tag"), "source": source, "ingested_at": ts_now})
    elif kind == "citizen_reports":
        db.upsert("citizen_reports", {**{k: row.get(k) for k in (
            "report_id", "ts", "channel", "text", "language", "landmark", "dma_id_hint", "lat", "lon",
            "duplicate_of")}, "source": source, "ingested_at": ts_now})
    elif kind == "work_orders":
        db.upsert("work_orders", {**{k: row.get(k) for k in (
            "wo_id", "dma_id", "opened_at", "type", "status", "priority_hint", "sla_hours_remaining",
            "assignee_role", "closed_at", "resolution_code", "notes")}, "source": source})
    elif kind == "pressure_events":
        db.upsert("pressure_events", {**{k: row.get(k) for k in (
            "event_id", "dma_id", "ts_start", "ts_end", "severity", "pressure_kpa", "sensor_id",
            "feed_status")}, "source": source})
        if row.get("sensor_id") and row.get("feed_status"):
            existing = db.q("SELECT * FROM sensor_status WHERE sensor_id=?", (row["sensor_id"],))
            last = row.get("ts_end") or row.get("ts_start")
            if not existing or (existing[0]["source"] == "pressure_events" and existing[0]["last_live_at"] < last):
                db.upsert("sensor_status", {"sensor_id": row["sensor_id"], "dma_id": row["dma_id"],
                                            "feed_status": row["feed_status"], "last_live_at": last,
                                            "source": "pressure_events", "updated_at": ts_now})
    else:
        table = TABLE_KEYS[kind]
        cols = [c for c in load_schema(kind)["properties"]]
        db.upsert(table, {c: row.get(c) for c in cols})


def ingest_rows(kind, rows, source):
    """rows: list of dicts of raw strings. Returns summary dict."""
    dmas = known_dmas()
    accepted, rejected = 0, []
    for i, raw in enumerate(rows, start=2):  # row 1 is the CSV header
        row = coerce_row(kind, raw)
        errs = validate(kind, row, dmas)
        if errs:
            rejected.append({"row_num": i, "errors": errs})
            db.ex("INSERT INTO rejections (ts, kind, source, row_num, raw, errors) VALUES (?,?,?,?,?,?)",
                  (db.now_iso(), kind, source, i, json.dumps(raw, ensure_ascii=False), json.dumps(errs)))
            log_event("ingest_reject", kind=kind, source=source, row_num=i, errors=errs)
            continue
        _store(kind, row, source)
        if kind == "dma_master":
            dmas = (dmas or set()) | {row["dma_id"]}
        accepted += 1
    log_event("ingest_batch", kind=kind, source=source, accepted=accepted, rejected=len(rejected))
    from .observability import INGEST_ROWS
    INGEST_ROWS.labels(kind=kind, result="accepted").inc(accepted)
    INGEST_ROWS.labels(kind=kind, result="rejected").inc(len(rejected))
    _bump()
    return {"kind": kind, "source": source, "accepted": accepted, "rejected": len(rejected),
            "rejections": rejected}


def _bump():
    from .service import bump
    bump()


def ingest_csv_text(kind, text, source):
    if kind not in TABLE_KEYS:
        raise ValueError(f"unknown kind {kind}")
    text = text.lstrip("﻿")
    return ingest_rows(kind, list(csv.DictReader(io.StringIO(text))), source)


def ingest_csv_file(kind, path, source=None):
    return ingest_csv_text(kind, Path(path).read_text(encoding="utf-8"), source or Path(path).name)


# ---------- scenario JSON files ----------

def ingest_pressure_feed_status(doc, source):
    errs = [e.message for e in Draft202012Validator(load_schema("pressure_feed_status"),
                                                    format_checker=_fc).iter_errors(doc)]
    if errs:
        db.ex("INSERT INTO rejections (ts, kind, source, row_num, raw, errors) VALUES (?,?,?,?,?,?)",
              (db.now_iso(), "pressure_feed_status", source, 0, json.dumps(doc)[:2000], json.dumps(errs)))
        log_event("ingest_reject", kind="pressure_feed_status", source=source, errors=errs)
        return {"kind": "pressure_feed_status", "accepted": 0, "rejected": 1, "rejections": errs}
    db.set_state("global_ingest_status", doc["global_ingest_status"])
    dmas = known_dmas() or set()
    for s in doc["sensors"]:
        if s["dma_id"] not in dmas:
            continue
        prev = db.q("SELECT feed_status FROM sensor_status WHERE sensor_id=?", (s["sensor_id"],))
        db.upsert("sensor_status", {"sensor_id": s["sensor_id"], "dma_id": s["dma_id"],
                                    "feed_status": s["feed_status"], "last_live_at": s["last_live_at"],
                                    "source": source, "updated_at": db.now_iso()})
        db.audit("sensor", s["sensor_id"], "feed_status_update", f"ingest:{source}",
                 prev[0]["feed_status"] if prev else None, s["feed_status"],
                 {"dma_id": s["dma_id"], "last_live_at": s["last_live_at"]})
    for o in doc["dma_metric_overlay"]:
        # flags only: last known readings and their original timestamps are kept untouched
        db.ex("INSERT INTO flag_overlays (dma_id, applies_at, flags, source, ingested_at) VALUES (?,?,?,?,?)",
              (o["dma_id"], o["ts"], "|".join(o["data_quality_flags"]), source, db.now_iso()))
    log_event("ingest_batch", kind="pressure_feed_status", source=source,
              sensors=len(doc["sensors"]), overlays=len(doc["dma_metric_overlay"]),
              global_ingest_status=doc["global_ingest_status"])
    _bump()
    return {"kind": "pressure_feed_status", "accepted": len(doc["sensors"]) + len(doc["dma_metric_overlay"]),
            "rejected": 0}


def ingest_work_order_update(doc, source):
    errs = [e.message for e in Draft202012Validator(load_schema("work_order_update"),
                                                    format_checker=_fc).iter_errors(doc)]
    existing = db.q("SELECT * FROM work_orders WHERE wo_id=?", (doc.get("wo_id"),))
    if not existing:
        errs.append(f"wo_id {doc.get('wo_id')} not found")
    if errs:
        db.ex("INSERT INTO rejections (ts, kind, source, row_num, raw, errors) VALUES (?,?,?,?,?,?)",
              (db.now_iso(), "work_order_update", source, 0, json.dumps(doc), json.dumps(errs)))
        log_event("ingest_reject", kind="work_order_update", source=source, errors=errs)
        return {"kind": "work_order_update", "accepted": 0, "rejected": 1, "rejections": errs}
    wo = existing[0]
    merged = dict(wo)
    for k in ("status", "closed_at", "resolution_code", "notes"):
        if k in doc:
            merged[k] = doc[k]
    # owner (assignee_role) and every other field are preserved
    db.upsert("work_orders", merged)
    db.audit("work_order", wo["wo_id"], "status_change", f"ingest:{source}", wo["status"], merged["status"],
             {"closed_at": merged.get("closed_at"), "resolution_code": merged.get("resolution_code"),
              "notes": merged.get("notes"), "owner_preserved": wo["assignee_role"]},
             ts=merged.get("closed_at"))
    log_event("wo_update", wo_id=wo["wo_id"], from_status=wo["status"], to_status=merged["status"])
    from .cases import sync_case_from_wo
    sync_case_from_wo(merged, source)
    return {"kind": "work_order_update", "accepted": 1, "rejected": 0}


# ---------- baseline, history extension, scenarios ----------

def load_baseline(with_history=True):
    from .history import generate_history
    from .cases import seed_cases_from_work_orders
    db.reset_db()
    out = []
    for kind in BASELINE_ORDER:
        p = DATA_PACK / "samples" / f"{kind}.csv"
        if p.exists():
            out.append(ingest_csv_file(kind, p, f"samples/{kind}.csv"))
    db.set_state("global_ingest_status", "ok")
    if with_history:
        out.append(generate_history())
    seed_cases_from_work_orders()
    db.audit("system", "baseline", "baseline_loaded", "system", details={"files": [o["kind"] for o in out]})
    log_event("baseline_loaded")
    _bump()
    return out


SCENARIOS = {
    "A": "scenario_a_billing_spike", "B": "scenario_b_report_flood", "C": "scenario_c_stale_pressure",
    "D": "scenario_d_combined_stress", "E": "scenario_e_case_closure",
}
FILE_KIND = {
    "dma_metrics_overlay.csv": "dma_metrics", "dma_metrics_normalize.csv": "dma_metrics",
    "citizen_reports_burst.csv": "citizen_reports",
}


def replay_scenario(letter):
    letter = letter.upper()
    folder = DATA_PACK / "scenarios" / SCENARIOS[letter]
    if not folder.exists():
        raise FileNotFoundError(str(folder))
    src = f"scenario_{letter}"
    results = []
    before = _current_ranks()
    for p in sorted(folder.iterdir()):
        if p.name in FILE_KIND:
            results.append(ingest_csv_file(FILE_KIND[p.name], p, f"{src}/{p.name}"))
        elif p.name == "pressure_feed_status.json":
            results.append(ingest_pressure_feed_status(json.loads(p.read_text(encoding="utf-8")), src))
        elif p.name == "work_order_update.json":
            results.append(ingest_work_order_update(json.loads(p.read_text(encoding="utf-8")), src))
    db.audit("system", src, "scenario_replayed", "operator", details={"files": [r["kind"] for r in results]})
    after = _current_ranks(refresh=True)
    changes = {d: {"before": before.get(d), "after": after.get(d)} for d in after if before.get(d) != after.get(d)}
    db.audit("system", src, "rank_refresh", "system", details={"rank_changes": changes})
    log_event("scenario_replayed", scenario=letter, rank_changes=changes)
    return {"scenario": letter, "results": results, "rank_changes": changes}


def _current_ranks(refresh=False):
    from .service import compute_queue
    try:
        return {i["dma_id"]: i["rank"] for i in compute_queue(store=refresh)["items"]}
    except Exception:
        return {}


def apply_holdout():
    """Partial rows: supply missing fields from the last known record, flag estimated, mark source."""
    p = DATA_PACK / "samples" / "holdout_injection.csv"
    rows = list(csv.DictReader(io.StringIO(p.read_text(encoding="utf-8"))))
    complete = []
    for r in rows:
        last = db.q("SELECT * FROM dma_metrics WHERE dma_id=? ORDER BY ts DESC LIMIT 1", (r["dma_id"],))
        if not last:
            continue
        L = last[0]
        complete.append({"dma_id": r["dma_id"], "ts": r["ts"], "night_flow_kl_h": r["night_flow_kl_h"],
                         "metered_consumption_kl": str(L["metered_consumption_kl"]),
                         "inflow_kl": str(max(L["inflow_kl"], float(r["night_flow_kl_h"]) * 24 + 1)),
                         "data_quality_flags": "estimated", "ground_truth_tag": r["ground_truth_tag"]})
    return ingest_rows("dma_metrics", complete, "holdout_injection")


def as_of():
    from .config import AS_OF_OVERRIDE
    if AS_OF_OVERRIDE:
        return parse_ts(AS_OF_OVERRIDE)
    cands = []
    for sql in ("SELECT MAX(ts) m FROM dma_metrics", "SELECT MAX(ts) m FROM citizen_reports",
                "SELECT MAX(ts_start) m FROM pressure_events", "SELECT MAX(ts_end) m FROM pressure_events",
                "SELECT MAX(applies_at) m FROM flag_overlays", "SELECT MAX(closed_at) m FROM work_orders",
                "SELECT MAX(last_live_at) m FROM sensor_status"):
        m = db.q(sql)[0]["m"]
        if m:
            cands.append(parse_ts(m))
    return max(cands) if cands else datetime.now(timezone.utc)
