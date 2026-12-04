"""SQLite storage. One file, no server. Every table the platform needs."""
import json
import sqlite3
import threading
from datetime import datetime, timezone

from .config import DB_PATH

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS dma_master (
  dma_id TEXT PRIMARY KEY, name TEXT, zone_code TEXT, centroid_lat REAL, centroid_lon REAL,
  population_est INTEGER, pipe_km_est REAL, parent_dma_id TEXT);
CREATE TABLE IF NOT EXISTS dma_metrics (
  dma_id TEXT, ts TEXT, metered_consumption_kl REAL, night_flow_kl_h REAL, inflow_kl REAL,
  data_quality_flags TEXT, ground_truth_tag TEXT, source TEXT, ingested_at TEXT,
  PRIMARY KEY (dma_id, ts));
CREATE TABLE IF NOT EXISTS flag_overlays (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dma_id TEXT, applies_at TEXT, flags TEXT, source TEXT, ingested_at TEXT);
CREATE TABLE IF NOT EXISTS sensor_status (
  sensor_id TEXT PRIMARY KEY, dma_id TEXT, feed_status TEXT, last_live_at TEXT, source TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS citizen_reports (
  report_id TEXT PRIMARY KEY, ts TEXT, channel TEXT, text TEXT, language TEXT, landmark TEXT,
  dma_id_hint TEXT, lat REAL, lon REAL, duplicate_of TEXT, source TEXT, ingested_at TEXT);
CREATE TABLE IF NOT EXISTS work_orders (
  wo_id TEXT PRIMARY KEY, dma_id TEXT, opened_at TEXT, type TEXT, status TEXT, priority_hint TEXT,
  sla_hours_remaining REAL, assignee_role TEXT, closed_at TEXT, resolution_code TEXT, notes TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS pressure_events (
  event_id TEXT PRIMARY KEY, dma_id TEXT, ts_start TEXT, ts_end TEXT, severity TEXT, pressure_kpa REAL,
  sensor_id TEXT, feed_status TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS critical_sites (
  site_id TEXT PRIMARY KEY, name TEXT, site_type TEXT, dma_id TEXT, lat REAL, lon REAL);
CREATE TABLE IF NOT EXISTS crews (
  crew_id TEXT PRIMARY KEY, crew_name TEXT, crew_type TEXT, assignee_role TEXT, shift TEXT,
  shift_start TEXT, shift_end TEXT, status TEXT, base_zone_code TEXT, max_jobs_per_shift INTEGER);
CREATE TABLE IF NOT EXISTS landmark_gazetteer (
  landmark_id TEXT PRIMARY KEY, landmark TEXT, aliases TEXT, dma_id TEXT, lat REAL, lon REAL);
CREATE TABLE IF NOT EXISTS cases (
  case_id TEXT PRIMARY KEY, dma_id TEXT, wo_id TEXT, title TEXT, status TEXT, owner TEXT,
  assigned_crew TEXT, next_step TEXT, priority_at_open REAL, confidence_at_open REAL,
  created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, entity_type TEXT, entity_id TEXT, action TEXT,
  actor TEXT, from_status TEXT, to_status TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS rejections (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, kind TEXT, source TEXT, row_num INTEGER, raw TEXT, errors TEXT);
CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT, computed_at TEXT, as_of TEXT, policy_version TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS system_state (key TEXT PRIMARY KEY, value TEXT);
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


_con = None


def get_con():
    global _con
    if _con is None:
        _con = connect()
        _con.executescript(SCHEMA)
    return _con


def reset_db():
    global _con
    with _lock:
        if _con is not None:
            _con.close()
            _con = None
        for suffix in ("", "-wal", "-shm"):
            p = DB_PATH.with_name(DB_PATH.name + suffix)
            if p.exists():
                p.unlink()
        get_con()


def q(sql, params=()):
    with _lock:
        cur = get_con().execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def ex(sql, params=()):
    with _lock:
        con = get_con()
        cur = con.execute(sql, params)
        con.commit()
        return cur.lastrowid


def exmany(sql, rows):
    with _lock:
        con = get_con()
        con.executemany(sql, rows)
        con.commit()


def upsert(table, row: dict):
    cols = list(row.keys())
    sql = f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
    ex(sql, tuple(row[c] for c in cols))


def get_state(key, default=None):
    r = q("SELECT value FROM system_state WHERE key=?", (key,))
    return json.loads(r[0]["value"]) if r else default


def set_state(key, value):
    ex("INSERT OR REPLACE INTO system_state (key, value) VALUES (?, ?)", (key, json.dumps(value)))


def audit(entity_type, entity_id, action, actor, from_status=None, to_status=None, details=None, ts=None):
    ex("INSERT INTO audit_log (ts, entity_type, entity_id, action, actor, from_status, to_status, details) "
       "VALUES (?,?,?,?,?,?,?,?)",
       (ts or now_iso(), entity_type, entity_id, action, actor, from_status, to_status,
        json.dumps(details or {}, ensure_ascii=False)))
