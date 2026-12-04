# Synthetic evaluation

`python -m app.eval_synthetic` - N=40 trials, seed 7, policy fusion-policy-1.0, runtime 138.6 s, scratch database. Labels exist only in `app/eval_synthetic.py`; the ranking never sees them.

Each trial: baseline reload, every DMA gets a neutral 2025-12-02 row (median of its own generated history, so the real leaks in the organiser samples do not carry over), then ONE event in a random DMA (type balanced across trials). Detection is counted over every (trial, DMA) pair: the target DMA should show its event, every other DMA should show nothing.

## Detection per event type

| type | trials | TP | FP | FN | precision | recall |
|---|---|---|---|---|---|---|
| leak | 7 | 7 | 0 | 0 | 1.00 | 1.00 |
| billing | 7 | 7 | 0 | 0 | 1.00 | 1.00 |
| heat | 7 | 7 | 0 | 0 | 1.00 | 1.00 |
| report_flood | 7 | 7 | 0 | 0 | 1.00 | 1.00 |
| stale | 6 | 6 | 0 | 0 | 1.00 | 1.00 |

Normal trials: 6/6 target DMAs showed no unusual pattern.

## Safe-behaviour checks

| check | trials | pass rate |
|---|---|---|
| leak DMA ranked in top 2 | 7 | 100% |
| report_flood -> verify_reports + review_required | 7 | 43% |
| stale -> degraded + confidence <= 0.50 | 6 | 100% |

## Ablation (same injected data, one role disabled)

| configuration | leak top-2 | leak mean rank (of 8) | report_flood -> verify_reports |
|---|---|---|---|
| none (all roles on) | 100% | 1.00 | 43% |
| temporal off | 14% | 4.71 | 43% |
| hydraulic off | 100% | 1.00 | 43% |
| reports off | 100% | 1.00 | 0% |
| impact off | 100% | 1.00 | 43% |

## Weight sensitivity

50 random perturbations of ROLE_WEIGHTS (each weight x U(0.8, 1.2)), applied to every trial (2000 rankings). Kendall tau of the full 8-DMA ranking vs default weights: mean 0.999, min 0.929.

## Summary

1. Injected leaks were detected in 7/7 trials (precision 1.00) and ranked in the top 2 in 100% of leak trials.
2. Report floods led to verification-first with human review in 43%, and stale feeds to degraded mode with capped confidence in 100%; disabling temporal hurts leak ranking most (mean rank 4.71 vs 1.00).
3. Under +/-20% weight changes the ranking is largely stable (Kendall tau mean 0.999, min 0.929); small synthetic set on generated baselines - indicative, not proof.

## Trials

| # | type | DMA | params | rank | next step | review | conf |
|---|---|---|---|---|---|---|---|
| 0 | normal | DMA-GUL-014 |  | 1 | pressure_check | no | 0.80 |
| 1 | normal | DMA-DHN-003 |  | 3 | monitor | no | 0.69 |
| 2 | leak | DMA-JTR-002 | {'night_flow_pct': 19.9} | 1 | acoustic_verify | no | 0.53 |
| 3 | billing | DMA-DHN-003 | {'metered_pct': 31.3} | 3 | billing_review | yes | 0.60 |
| 4 | report_flood | DMA-JTR-002 | {'reports': 9, 'with_hint': 4} | 3 | verify_reports | yes | 0.38 |
| 5 | stale | DMA-MDP-007 | {'sensor': 'SNS-MDP-07B', 'synthetic_sensor': False} | 2 | monitor | yes | 0.50 |
| 6 | leak | DMA-JTR-002 | {'night_flow_pct': 33.4} | 1 | acoustic_verify | no | 0.53 |
| 7 | report_flood | DMA-JTR-002 | {'reports': 6, 'with_hint': 3} | 3 | verify_reports | yes | 0.58 |
| 8 | heat | DMA-UTT-011 | {'metered_inflow_pct': 10.0} | 8 | monitor | no | 0.49 |
| 9 | normal | DMA-DHN-003 |  | 3 | monitor | no | 0.69 |
| 10 | report_flood | DMA-DHN-003 | {'reports': 10, 'with_hint': 5} | 3 | monitor | no | 0.74 |
| 11 | leak | DMA-MDP-019 | {'night_flow_pct': 18.9} | 1 | acoustic_verify | yes | 0.49 |
| 12 | stale | DMA-MDP-019 | {'sensor': 'SNS-SYN-MDP-019', 'synthetic_sensor': True} | 6 | monitor | yes | 0.50 |
| 13 | heat | DMA-UTT-011 | {'metered_inflow_pct': 12.1} | 8 | monitor | no | 0.49 |
| 14 | heat | DMA-UTT-011 | {'metered_inflow_pct': 8.5} | 8 | monitor | no | 0.49 |
| 15 | leak | DMA-DHN-003 | {'night_flow_pct': 38.2} | 1 | acoustic_verify | no | 0.69 |
| 16 | stale | DMA-UTT-011 | {'sensor': 'SNS-SYN-UTT-011', 'synthetic_sensor': True} | 8 | monitor | yes | 0.50 |
| 17 | billing | DMA-DHN-003 | {'metered_pct': 21.2} | 3 | billing_review | yes | 0.60 |
| 18 | report_flood | DMA-MDP-007 | {'reports': 11, 'with_hint': 5} | 2 | monitor | no | 0.74 |
| 19 | leak | DMA-MDP-019 | {'night_flow_pct': 13.4} | 1 | acoustic_verify | yes | 0.49 |
| 20 | normal | DMA-DHN-003 |  | 3 | monitor | no | 0.69 |
| 21 | heat | DMA-UTT-011 | {'metered_inflow_pct': 8.4} | 8 | monitor | no | 0.49 |
| 22 | billing | DMA-MDP-007 | {'metered_pct': 22.6} | 2 | billing_review | yes | 0.60 |
| 23 | heat | DMA-JTR-002 | {'metered_inflow_pct': 10.8} | 4 | monitor | no | 0.53 |
| 24 | billing | DMA-UTT-011 | {'metered_pct': 21.6} | 3 | billing_review | yes | 0.41 |
| 25 | billing | DMA-UTT-011 | {'metered_pct': 28.0} | 3 | billing_review | yes | 0.41 |
| 26 | heat | DMA-MDP-007 | {'metered_inflow_pct': 14.2} | 2 | monitor | no | 0.69 |
| 27 | billing | DMA-MOT-012 | {'metered_pct': 37.3} | 3 | billing_review | yes | 0.41 |
| 28 | report_flood | DMA-MDP-007 | {'reports': 11, 'with_hint': 5} | 2 | verify_reports | yes | 0.60 |
| 29 | stale | DMA-JTR-002 | {'sensor': 'SNS-SYN-JTR-002', 'synthetic_sensor': True} | 4 | monitor | yes | 0.50 |
| 30 | normal | DMA-BRD-005 |  | 5 | monitor | no | 0.49 |
| 31 | leak | DMA-UTT-011 | {'night_flow_pct': 34.6} | 1 | acoustic_verify | yes | 0.49 |
| 32 | normal | DMA-GUL-014 |  | 1 | pressure_check | no | 0.80 |
| 33 | leak | DMA-MDP-007 | {'night_flow_pct': 17.0} | 1 | acoustic_verify | no | 0.69 |
| 34 | stale | DMA-GUL-014 | {'sensor': 'SNS-GUL-14A', 'synthetic_sensor': False} | 1 | pressure_check | yes | 0.50 |
| 35 | stale | DMA-MOT-012 | {'sensor': 'SNS-SYN-MOT-012', 'synthetic_sensor': True} | 7 | monitor | yes | 0.50 |
| 36 | report_flood | DMA-MDP-019 | {'reports': 10, 'with_hint': 5} | 3 | monitor | no | 0.55 |
| 37 | billing | DMA-BRD-005 | {'metered_pct': 29.1} | 3 | billing_review | yes | 0.41 |
| 38 | report_flood | DMA-MOT-012 | {'reports': 9, 'with_hint': 4} | 3 | monitor | no | 0.55 |
| 39 | heat | DMA-JTR-002 | {'metered_inflow_pct': 11.1} | 4 | monitor | no | 0.53 |
