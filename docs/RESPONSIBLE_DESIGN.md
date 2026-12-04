# Responsible design note — human review boundaries

## What the system never does
- Never dispatches a crew, controls a valve, changes billing or service. Crew output is a **suggestion**;
  assignment needs a named human actor, an owner, and (when `review_required`) an explicit review confirmation.
- Never claims theft or illegal use. `illegal_connection_review` is shown as "connection review (not a finding)".
- Never shows high confidence on stale, missing or conflicting data (caps 0.50 stale / 0.35 offline;
  conflict −0.15; missing role ×0.8).
- Never invents readings: explanations (EN + Bangla) are templates filled only from stored evidence fields.
  No LLM is used.

## Wording
"suspected loss", "needs verification", "unusual pattern", "provisional". No verdicts.

## Where humans decide (shown on every queue item)
- Whether to send the suggested crew; whether acoustic results justify excavation.
- Whether citizen reports are credible after call-back (report floods are dampened, not trusted).
- Whether a billing batch explains a spike (desk review, no field dispatch).

## Known false-positive sources (documented, handled)
| Source | Signature | Handling |
|---|---|---|
| Billing batch | metered ↑, inflow flat, apparent loss < 0 | R1 artifact, desk review |
| Demand surge (heat) | metered and inflow ↑, night flow flat | demand pattern, leak score capped |
| Viral / duplicate reports | many near-identical social posts | dedup + social ×0.5 + R2 verification-first |
| Stale sensor | feed stale/offline, flags | degraded mode, frozen inputs, cap |

## Privacy
Synthetic IDs only. Logs are JSON with phone/e-mail redaction; report text is not logged, only IDs.
No secrets in code; config is environment variables.
