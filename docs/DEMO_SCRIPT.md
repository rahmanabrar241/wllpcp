# Live demo script (rehearse twice)

Start: `docker compose up` (or `run.bat`). Open UI http://localhost:8501. Ingest tab → **Reset baseline**.

## Baseline (30 s)
Queue tab: GUL-014 and MDP-007 at the top. Open GUL-014: night flow +18% vs 29-day baseline, CUSUM drift,
WO-8831 open 13 d, clinic 147 m, CREW-N1 suggested (job 1/2). Point at **ranking factors**, **alternatives
considered**, **humans still decide**. Switch language to বাংলা → Bangla alert.

## Scenario B — report flood (2 min)
1. Ingest tab → **B: Report flood**.
2. Queue: DHN-003 priority jumps from ~3 to ~16 (rank #3), **⚠️ human review**, confidence medium (not high).
3. Open DHN-003: "Report flood: 10 raw vs 4 unique; 80% social"; conflict box "reports elevated while metrics
   flat"; next step **Verification-first**; rule R2 in policy trace; hydraulic confidence halved in factors.
4. Reports table: duplicate clusters, `resolve_method` gazetteer for reports without a DMA hint.
Message: volume is not truth; we verify before committing the only night crew.

## Scenario C — stale pressure (2 min)
1. Ingest tab → **C: Stale pressure**. Banner: ingest DEGRADED. Sidebar: SNS-GUL-14A stale, SNS-MDP-07B offline,
   SNS-DHN-03 live.
2. Queue: GUL-014 and MDP-007 show 🟠 DEGRADED, confidence capped 0.50 / 0.35, review required.
3. Open GUL-014: "rank inputs frozen at 14:32Z", "showing last known readings observed 2025-12-01T00:00Z",
   next step marked **PROVISIONAL**; Bangla alert says the sensor is delayed and confidence is medium.
4. DHN-003 unaffected (live).
Message: per-DMA degraded mode, no false certainty, timestamps preserved.

## Case flow (1 min)
Cases tab → CASE for GUL-014 → **assigned** (owner crew_lead_night, CREW-N1) → **acknowledged** →
**in_progress**. Try assigning a review-required case without the checkbox → refused (409). Audit trail below.

## Resilience (1 min)
Ops tab → Disable **reports** → queue banner "role gap", items review_required. Disable **fusion** → fallback
ranker banner. Re-enable. Upload `invalid_ingest.csv` → 6/6 rejected with reasons. Show `/metrics`.

## If asked: Scenario E
Reset → E: WO-8831 closed (leak_repaired), case auto-resolved by `system:wo_sync`, owner preserved,
GUL-014 drops to monitoring; audit shows status change + rank refresh.
