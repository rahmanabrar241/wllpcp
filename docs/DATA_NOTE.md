# Data note

## Sources
All data is the organiser's synthetic `Data_Pack/` plus our own generated history. No real customer data,
no public data added. Timestamps are UTC (Bangladesh local = UTC+6).

## Original rows
Loaded unchanged from `samples/*.csv` and stored with `source = samples/<file>`. Scenario rows are stored with
`source = scenario_<X>/<file>`. Holdout rows with `source = holdout_injection`.

## Generated history (required extension)
- File: `runtime/generated/dma_metrics_generated.csv`, DB `source = generated:history-v1`,
  `ground_truth_tag = generated_normal`.
- 28 daily rows per DMA, ending the day before that DMA's first real row (8 DMAs → 224 rows). Seed 42.
- Base values = the DMA's earliest real `ok` row. Model (normal operation only, no leaks injected):
  - metered = base_metered × (1 + 0.03·sin(2π·dow/7) + N(0, 0.015))
  - apparent loss = base_loss × (1 + N(0, 0.05)); inflow = metered + loss
  - night flow = base_night × (1 + 0.01·sin(2π·dow/7) + N(0, 0.015)), kept < inflow/24
- Why: temporal baselines need a multi-week window; the pack has 1–4 days per DMA.

## Assumptions
- A DMA's normal state equals its earliest real `ok` reading (true for the pack; would be wrong if a DMA was
  already leaking on day 1).
- Baseline excludes the 3 most recent days and any non-`ok` or negative-apparent-loss row, so an ongoing
  leak or billing batch does not contaminate it.
- `sla_hours_remaining` is used as given (no reference time in the pack).
- Reports older than 24 h do not drive rank; window for "recent" is 6 h.
- Data clock (`as_of`) = latest event time in the data, so scenario replays behave as "now".

## Quirks handled in ingest
CSV flags string → array; literal `null`; missing `dma_id_hint` → gazetteer / nearest centroid / review;
Banglish labelled `en` re-detected; duplicate reports without `duplicate_of` → TF-IDF + time window;
billing batch negative apparent loss → artifact pattern; flags-only overlays keep last readings and their
original timestamps; invalid rows rejected and logged.

## Validation
`python -m app.validate` (ground_truth_tag used only there): see `validation_results.md`.

## Limitations
- Baselines are mostly generated: z-scores reflect our noise model, not real network variability.
- Very small labelled set (22 rows): results show the logic works, not field accuracy.
- Role weights and thresholds are hand-set and documented, not learned from field outcomes.
- Map polygons exist for 2 of 8 DMAs; others are shown as centroids.
- No hydraulic model; pressure is used as event evidence only.
