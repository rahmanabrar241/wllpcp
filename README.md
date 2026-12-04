# Water Loss & Leak Prioritization Command Platform

NeuraHack 2026 Final — team Riding Sun. CPU only, no secrets, no external APIs.

Operator platform for a water utility control room: ingests DMA metrics, citizen reports (BN/EN/Banglish),
work orders, pressure events and feed status; runs **4 intelligence roles** (temporal/NRW anomaly, hydraulic
stress, citizen-report NLP, impact ranker) into a **fusion policy layer** that ranks what to investigate under
crew limits, emits confidence / `review_required`, and supports **human-owned cases** with a full audit trail.

## 1. Quick start (Docker — recommended)

Prerequisites: Docker Desktop / Docker Engine with Compose v2. Put the organiser `Data_Pack/` folder in the
repo root (same level as this README).

```bash
docker compose up --build
```

- Operator UI: http://localhost:8501
- API + docs: http://localhost:8000/docs
- Health: `curl http://localhost:8000/health`  (expect `"status":"ok"`, `"db":"ok"`)
- Metrics (Prometheus format): `curl http://localhost:8000/metrics`

The API loads `Data_Pack/samples/*` and generates labelled history on first start.

## 2. Quick start without Docker (equivalent short sequence)

Python 3.10+.

```bash
./run.sh            # Linux / macOS
run.bat             # Windows
```

Manual equivalent:

```bash
pip install -r requirements.txt
python -m app.cli reset                                   # load baseline + generated history
uvicorn app.main:app --port 8000                          # terminal 1
API_URL=http://localhost:8000 streamlit run ui/app.py     # terminal 2
```

## 3. Loading data and replaying scenarios

| Action | CLI | API | UI |
|---|---|---|---|
| Load baseline (samples + generated history) | `python -m app.cli reset` | `POST /admin/reset` | Ingest tab → Reset |
| Replay scenario A–E | `python -m app.cli scenario B` | `POST /scenario/B` | Ingest tab → buttons |
| Invalid-ingest test | `python -m app.cli invalid` | `POST /ingest/dma_metrics` (CSV body) | Ingest tab → upload |
| Holdout self-test | `python -m app.cli holdout` | `POST /admin/holdout` | Ingest tab |
| Ingest any CSV | — | `POST /ingest/{kind}?source=name` with `text/csv` body | Ingest tab |

Scenario folders are read from `Data_Pack/scenarios/scenario_*`. Tie-break replay of B + C on one baseline:
`reset` → `scenario B` → `scenario C`.

## 4. Tests, validation, load test

```bash
python -m pytest -q                                       # ingest + scenario A/B/C/E + role-down tests
python -m app.validate                                    # offline detection check -> docs/validation_results.md
python loadtest/load_test.py --url http://localhost:8000  # -> docs/load_test_results.md
```

## 5. Resilience demo

- Ops tab → **Disable reports** (or any role): fusion uses remaining roles, every item shows the gap and is
  `review_required`.  API: `POST /admin/roles/reports?enabled=false`
- **Disable fusion**: fallback ranker (work orders + report counts), banner, all items manual review.
- **Invalid ingest**: upload `samples/invalid_ingest.csv` → 6/6 rejected and logged (`GET /rejections`).
- **Stale data** (Scenario C): per-DMA degraded mode, confidence capped (stale 0.50 / offline 0.35),
  last readings shown with original timestamps.
- **API down**: UI keeps the last good queue on screen, read-only, with a "do not dispatch" banner.
- Low confidence → `review_required`; assignment of a review-required case is refused unless the operator ticks
  "I reviewed the evidence". Nothing is ever dispatched automatically.

## 6. Repository map

```
app/main.py           FastAPI: /queue /dma/{id} /cases /audit /ingest /scenario /health /metrics /admin
app/ingest.py         CSV/JSON -> coercion -> JSON-schema validation -> referential checks -> SQLite; rejections
app/history.py        labelled history generator (28 days per DMA, seed 42)
app/intel/temporal.py Role 1  robust baseline z-scores, CUSUM, IsolationForest, artifact/demand/leak patterns
app/intel/hydraulic.py Role 2 pressure events, feed status, work-order age/SLA
app/intel/reports.py  Role 3  BN/EN/Banglish NLP: normalise, language fix, gazetteer->DMA, TF-IDF dedup, viral dampening
app/intel/impact.py   Role 4  critical sites, population, NRW band; constrained crew planner
app/intel/fusion.py   Fusion policy R1-R9 -> priority, confidence, review_required, next step, trace
app/intel/explain.py  EN + Bangla templated alerts from stored evidence only
app/cases.py          case workflow + audit; WO closure sync
app/service.py        orchestration, role isolation, fallback ranker, snapshot cache
ui/app.py             Streamlit operator UI
docs/                 architecture, data note, responsible design, demo script, results
```

## 7. Configuration (env vars, no secrets)

`DATA_PACK`, `DB_PATH`, `LOG_DIR`, `HISTORY_DAYS` (28), `SEED` (42), `AS_OF` (optional fixed data clock),
`API_URL` (UI → API). Logs: `runtime/logs/app.jsonl` (JSON lines, phone/e-mail redaction).
