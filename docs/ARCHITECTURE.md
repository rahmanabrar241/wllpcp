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
  T --> F{Fusion policy R1-R9}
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
