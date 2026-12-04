# Offline validation - temporal role

Ground-truth tags are read only by this script; the ranking never sees them.

- Rows evaluated: 22 (real samples, scenario A/D overlays, holdout injection)
- Pattern accuracy: 22/22
- Leak detection: precision 0.83, recall 1.00 (TP 5, FP 1, FN 0, TN 16)
- Caveat: very small labelled set; baselines are generated history (see DATA_NOTE.md).
- Note: a leak 'FP' on DMA-MDP-007 2025-12-03 (Scenario D, tagged heat_demand_surge) is expected: night flow is still ~+60% from the 11-30 leak, so the platform reports a multi-cause (leak + demand).

| DMA | day | source | truth | predicted | match | night-flow % vs baseline |
|---|---|---|---|---|---|---|
| DMA-BRD-005 | 2025-12-01 | samples/dma_metrics.csv | normal | normal | yes | -0.2 |
| DMA-BRD-005 | 2025-12-02 | holdout_injection | leak | leak | yes | 66.9 |
| DMA-DHN-003 | 2025-11-28 | samples/dma_metrics.csv | normal | normal | yes | 0.3 |
| DMA-DHN-003 | 2025-11-29 | samples/dma_metrics.csv | normal | normal | yes | -0.5 |
| DMA-DHN-003 | 2025-11-30 | samples/dma_metrics.csv | artifact | artifact | yes | 1.1 |
| DMA-DHN-003 | 2025-12-01 | samples/dma_metrics.csv | normal | normal | yes | 0.3 |
| DMA-GUL-014 | 2025-11-28 | samples/dma_metrics.csv | normal | normal | yes | 0.3 |
| DMA-GUL-014 | 2025-11-29 | samples/dma_metrics.csv | normal | normal | yes | 5.2 |
| DMA-GUL-014 | 2025-11-30 | samples/dma_metrics.csv | normal | normal | yes | 9.0 |
| DMA-GUL-014 | 2025-12-01 | samples/dma_metrics.csv | leak | leak | yes | 18.2 |
| DMA-JTR-002 | 2025-12-01 | samples/dma_metrics.csv | normal | normal | yes | 0.3 |
| DMA-JTR-002 | 2025-12-02 | scenario_a_billing_spike | artifact | artifact | yes | 0.4 |
| DMA-MDP-007 | 2025-11-28 | samples/dma_metrics.csv | normal | normal | yes | -0.5 |
| DMA-MDP-007 | 2025-11-29 | samples/dma_metrics.csv | demand | demand | yes | 0.8 |
| DMA-MDP-007 | 2025-11-30 | samples/dma_metrics.csv | leak | leak | yes | 51.0 |
| DMA-MDP-007 | 2025-12-01 | samples/dma_metrics.csv | leak | leak | yes | 55.2 |
| DMA-MDP-007 | 2025-12-02 | scenario_d_combined_stress | leak | leak | yes | 59.8 |
| DMA-MDP-007 | 2025-12-03 | scenario_d_combined_stress | demand | demand, leak | yes | 60.7 |
| DMA-MDP-019 | 2025-12-01 | samples/dma_metrics.csv | normal | normal | yes | -0.1 |
| DMA-MOT-012 | 2025-12-01 | samples/dma_metrics.csv | normal | normal | yes | -0.2 |
| DMA-UTT-011 | 2025-12-01 | samples/dma_metrics.csv | normal | normal | yes | 0.6 |
| DMA-UTT-011 | 2025-12-02 | holdout_injection | normal | normal | yes | -0.3 |
