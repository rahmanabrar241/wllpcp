# Architecture

```mermaid
flowchart LR
  subgraph Ingest
    S[Data_Pack samples CSV] --> V[Coerce + JSON-schema validate + referential checks]
    SC[Scenario bundles A-E CSV/JSON] --> V
    API_IN[POST /ingest/kind] --> V
    V -->|valid| DB[(SQLite)]
    V -->|invalid| REJ[rejections table + JSON log]
    G[History generator labelled] --> DB
  end
  subgraph Intelligence roles
    DB --> T[1 Temporal NRW anomaly<br/>robust z, CUSUM, IsolationForest]
    DB --> H[2 Hydraulic stress<br/>pressure events, feed status, WO age/SLA]
    DB --> R[3 Citizen reports NLP<br/>gazetteer, TF-IDF dedup, viral dampening]
    T --> I[4 Impact ranker<br/>critical sites, population, NRW band]
  end
  T --> F{Fusion policy R1-R11}
  H --> F
  R --> F
  I --> F
  F --> Q[Ranked queue + confidence + review_required]
  Q --> CP[Crew planner - suggestion only]
  Q --> X[EN/BN explanations from evidence]
  Q --> UI[Streamlit operator UI]
  UI --> CASES[Case workflow + audit]
  CASES --> DB
  subgraph Monitoring
    M[/health, /metrics Prometheus/] 
    L[JSON logs: ingest, fusion, case events]
  end
  F -.-> L
  V -.-> L
  CASES -.-> L
  Q -.-> M
```

## Data flow
1. Ingest validates every row against the organiser JSON schemas (CSV strings coerced, `|` flags split,
   literal `null` handled), checks `dma_id` against `dma_master`, and stores valid rows with a `source` label.
2. History generator adds 28 labelled days per DMA before its first real row (never touches real rows).
3. `GET /queue` runs the 4 roles independently (each isolated: an exception or operator switch removes only that role),
   then fusion, then the crew planner and explanations. Result is cached per data version and stored as a snapshot.
4. Operators open/assign/acknowledge/resolve/escalate cases. Every transition, WO update, sensor change, scenario
   replay and rank refresh goes to `audit_log`.

## Failure handling
| Failure | Behaviour |
|---|---|
| One role throws / disabled | fused from remaining roles, gap surfaced, `review_required` |
| Fusion down | fallback ranker, banner, everything manual review |
| Queue computation fails | last snapshot served read-only (`stale_snapshot: true`) |
| API unreachable from UI | last good queue shown read-only, "do not dispatch" banner |
| Invalid ingest | row rejected with reasons, stored, logged, counted in `/metrics` |
| Stale / offline feed | per-DMA degraded mode, confidence cap, rank inputs frozen at last live time |

## Ranking
```
signal     = Σ w_r·c_r·s_r / Σ w_r·c_r   (w: temporal .45, hydraulic .30, reports .25; c = role confidence)
priority   = 100 · signal · (0.6 + 0.4 · impact)
confidence = Σ w_r·c_r / Σ w_r  → rule adjustments (agreement +0.10, conflict −0.15, role missing ×0.8)
             → caps (stale 0.50, offline 0.35)
```

## Fusion rules
Source of truth: `app/intel/fusion.py` docstring. Every rule that fires is listed in the item's policy trace.

| Rule | When | Effect |
|---|---|---|
| R1 billing artifact | metered up, inflow flat | desk review, not a leak; no field dispatch |
| R2 reports up, SCADA flat | complaints without hydraulic evidence | verification-first, hydraulic confidence ×0.5, confidence −0.15, `review_required` |
| R3 silent loss | loss signal without complaints | noted, no penalty |
| R4 agreement | ≥2 roles strong | confidence +0.10 (max 0.90) |
| R5 stale / offline data | feed stale or offline | degraded mode, confidence cap 0.50 / 0.35, rank inputs frozen, `review_required` |
| R6 role unavailable | role error or switched off | fuse remaining roles, surface the gap, confidence ×0.8, `review_required` |
| R7 multi-cause | night-flow uplift + demand surge | combined narrative |
| R8 recently repaired | WO closed (leak_repaired) < 72 h and metrics normal | monitor, priority ×0.5 |
| R9 low confidence | confidence < 0.5 | `review_required` (no auto-dispatch exists at all) |
| R10 verification-first | next step is `verify_reports` | `review_required`, confidence cap 0.60 |
| R11 flood needs verification | step would be monitor but reports show a report flood | next step `verify_reports` (priority unchanged; R10 then adds review + cap) — a flood is never left at monitor |
