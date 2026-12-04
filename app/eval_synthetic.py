"""Synthetic evaluation (labels live ONLY in this script; ranking never sees them).

  python -m app.eval_synthetic [--n 40] [--seed 7] [--out docs/synthetic_eval_results.md]

Each trial: load_baseline(), then at 2025-12-02T00:00Z every DMA gets a NEUTRAL metrics row (median of its own
generated, label-free history, so the real leaks in the organiser samples do not carry over), and ONE event is
injected into a random DMA:
  leak          night flow +8..+40%, inflow + (night-flow increase x 24) kL
  billing       metered +20..+40%, inflow flat, flag billing_batch
  heat          metered and inflow +8..+15%, night flow flat
  report_flood  6-12 near-duplicate social reports in 30 min (half with dma_id_hint, half landmark only)
  stale         pressure_feed_status marks the DMA's sensor stale (synthetic sensor if the DMA has none)
  normal        no event
Metrics source is "synthetic_eval"; ground_truth_tag stays empty. Then: detection precision/recall per type,
leak-in-top-2, report_flood -> verify_reports + review, stale -> degraded + confidence <= 0.50; ablation with each
role disabled; sensitivity of the ranking to +/-20% ROLE_WEIGHTS perturbations (Kendall tau).
Always runs on a scratch database (refuses runtime/water.db) and restores role switches and weights afterwards."""
import os
import sys
import tempfile

if "app.config" not in sys.modules:  # force scratch DB + logs before the app reads its config
    _tmp = tempfile.mkdtemp(prefix="wllpcp_eval_")
    os.environ["DB_PATH"] = os.path.join(_tmp, "eval.db")
    os.environ["LOG_DIR"] = os.path.join(_tmp, "logs")

import argparse  # noqa: E402
import logging  # noqa: E402
import random  # noqa: E402
import statistics  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from scipy.stats import kendalltau  # noqa: E402

from . import db, ingest, service  # noqa: E402
from .config import DB_PATH, POLICY_VERSION, ROLE_WEIGHTS, ROOT  # noqa: E402
from .intel import fusion, impact  # noqa: E402
from .logs import get_logger  # noqa: E402

TYPES = ["leak", "billing", "heat", "report_flood", "stale", "normal"]
ROLES = ["temporal", "hydraulic", "reports", "impact"]
EVENT_TS = "2025-12-02T00:00:00Z"
SOURCE = "synthetic_eval"
LEAK_PATTERNS = {"night_flow_uplift", "apparent_loss_widening"}


# ---------------- injection ----------------
def neutral_rows():
    """Per DMA: median of its generated (label-free) history; inflow = metered + median apparent loss."""
    out = {}
    for d in db.q("SELECT dma_id FROM dma_master ORDER BY dma_id"):
        rows = db.q("SELECT * FROM dma_metrics WHERE dma_id=? AND source LIKE 'generated%'", (d["dma_id"],))
        met = statistics.median(r["metered_consumption_kl"] for r in rows)
        loss = statistics.median(r["inflow_kl"] - r["metered_consumption_kl"] for r in rows)
        out[d["dma_id"]] = {"metered": met, "night": statistics.median(r["night_flow_kl_h"] for r in rows),
                            "inflow": met + loss}
    return out


def metrics_row(dma, metered, night, inflow, flags="ok"):
    return {"dma_id": dma, "ts": EVENT_TS, "metered_consumption_kl": f"{metered:.1f}",
            "night_flow_kl_h": f"{night:.2f}", "inflow_kl": f"{inflow:.1f}", "data_quality_flags": flags,
            "ground_truth_tag": ""}


def inject(rng, trial, kind, target, neutral):
    rows, params = [], {}
    for dma, n in neutral.items():
        m, nf, inf, flags = n["metered"], n["night"], n["inflow"], "ok"
        if dma == target and kind == "leak":
            p = rng.uniform(8, 40)
            nf = n["night"] * (1 + p / 100)
            inf = n["inflow"] + (nf - n["night"]) * 24
            params = {"night_flow_pct": round(p, 1)}
        elif dma == target and kind == "billing":
            p = rng.uniform(20, 40)
            m, flags = n["metered"] * (1 + p / 100), "billing_batch"
            params = {"metered_pct": round(p, 1)}
        elif dma == target and kind == "heat":
            p = rng.uniform(8, 15)
            m, inf = n["metered"] * (1 + p / 100), n["inflow"] * (1 + p / 100)
            params = {"metered_inflow_pct": round(p, 1)}
        rows.append(metrics_row(dma, m, nf, inf, flags))
    _check(ingest.ingest_rows("dma_metrics", rows, SOURCE), len(rows))

    if kind == "report_flood":
        lm = db.q("SELECT landmark FROM landmark_gazetteer WHERE dma_id=? ORDER BY landmark_id", (target,))[0]["landmark"]
        k = rng.randint(6, 12)
        variants = ["", "!!", " pls help", " - still nothing", " WASA??", " since morning", " again"]
        reps = []
        for i in range(k):
            minute = 25 + round(i * 30 / k)  # 23:25 .. 23:54, i.e. a 30-min burst before the data clock
            reps.append({"report_id": f"RPT-SYN-{trial:03d}-{i:02d}", "ts": f"2025-12-01T23:{minute:02d}:00Z",
                         "channel": "social", "text": f"{lm} no water{rng.choice(variants)}", "language": "en",
                         "landmark": lm, "dma_id_hint": target if i < k // 2 else "", "lat": "", "lon": "",
                         "duplicate_of": ""})
        _check(ingest.ingest_rows("citizen_reports", reps, SOURCE), k)
        params = {"reports": k, "with_hint": k // 2}
    elif kind == "stale":
        s = db.q("SELECT sensor_id FROM sensor_status WHERE dma_id=?", (target,))
        sid = s[0]["sensor_id"] if s else f"SNS-SYN-{target[4:]}"
        doc = {"global_ingest_status": "degraded", "dma_metric_overlay": [],
               "sensors": [{"sensor_id": sid, "dma_id": target, "feed_status": "stale",
                            "last_live_at": "2025-12-01T21:00:00Z"}]}
        _check(ingest.ingest_pressure_feed_status(doc, SOURCE), 1)
        params = {"sensor": sid, "synthetic_sensor": not s}
    return params


def inject_leaks(leaks, neutral):
    """Neutral row for every DMA, night-flow leak (+pct%) on each DMA in `leaks` {dma_id: pct}."""
    rows = []
    for dma, n in neutral.items():
        nf, inf = n["night"], n["inflow"]
        if dma in leaks:
            nf = n["night"] * (1 + leaks[dma] / 100)
            inf = n["inflow"] + (nf - n["night"]) * 24
        rows.append(metrics_row(dma, n["metered"], nf, inf))
    _check(ingest.ingest_rows("dma_metrics", rows, SOURCE), len(rows))


def site_split():
    """DMAs with / without a critical site, as the impact role itself sees them (in DMA or within radius)."""
    with_site, without = {}, []
    for d in db.q("SELECT * FROM dma_master ORDER BY dma_id"):
        sites = impact.analyse_dma(d, None)["data"]["critical_sites"]
        if sites:
            with_site[d["dma_id"]] = sorted({s["site_type"] for s in sites})
        else:
            without.append(d["dma_id"])
    return with_site, without


def _check(res, expected):
    if res.get("accepted") != expected or res.get("rejected"):
        raise RuntimeError(f"synthetic ingest rejected rows: {res}")


# ---------------- scoring ----------------
def predicted(item):
    p, out = set(item["patterns"]), set()
    if p & LEAK_PATTERNS:
        out.add("leak")
    if "billing_artifact" in p:
        out.add("billing")
    if "demand_surge" in p:
        out.add("heat")
    if "report_flood" in p:
        out.add("report_flood")
    if item.get("degraded"):
        out.add("stale")
    return out


def ranking(items):
    return [i["dma_id"] for i in sorted(items, key=lambda x: (-x["priority"], x["dma_id"]))]


def _tau(ref, other):
    """Kendall tau between two orderings of the same DMAs."""
    return float(kendalltau([ref.index(d) for d in ref], [other.index(d) for d in ref]).statistic)


def _shift(ref, other):
    """Mean absolute rank shift per DMA."""
    return sum(abs(ref.index(d) - other.index(d)) for d in ref) / len(ref)


def compute_capturing_roles():
    """service.compute_queue, recording the exact role outputs fusion received (for re-fusion later)."""
    captured, real_fuse = [], fusion.fuse

    def spy(dma, roles, as_of):
        captured.append((dma, roles, as_of))
        return real_fuse(dma, roles, as_of)
    fusion.fuse = spy
    try:
        service.bump()
        q = service.compute_queue(store=False)
    finally:
        fusion.fuse = real_fuse
    return q, captured


def refuse_ranking(captured):
    return ranking([fusion.fuse(d, r, a) for d, r, a in captured])


def compute_without(role):
    db.set_state(f"role_enabled:{role}", False)
    try:
        service.bump()
        return service.compute_queue(store=False)
    finally:
        db.set_state(f"role_enabled:{role}", True)
        service.bump()


# ---------------- main loop ----------------
def run_dual(drng, k):
    """Competing leaks: two DMAs, same night-flow uplift (+/-5% of each other), exactly one with a critical site.
    Records whether the critical-site DMA ranks first with all roles on, and whether impact-off flips the order."""
    out = []
    for t in range(k):
        ingest.load_baseline()
        neutral = neutral_rows()
        with_site, without = site_split()
        site_dma, other = drng.choice(sorted(with_site)), drng.choice(without)
        p = drng.uniform(8, 40)
        q = p * drng.uniform(0.95, 1.05)
        p_site, p_other = (p, q) if drng.random() < 0.5 else (q, p)
        inject_leaks({site_dma: p_site, other: p_other}, neutral)
        service.bump()
        on = {i["dma_id"]: i for i in service.compute_queue(store=False)["items"]}
        off = {i["dma_id"]: i for i in compute_without("impact")["items"]}
        first_on = on[site_dma]["rank"] < on[other]["rank"]
        first_off = off[site_dma]["rank"] < off[other]["rank"]
        out.append({"trial": t, "site_dma": site_dma, "site_types": with_site[site_dma], "other": other,
                    "pct_site": round(p_site, 1), "pct_other": round(p_other, 1),
                    "exposure_site": on[site_dma]["role_details"]["impact"]["critical_exposure"],
                    "pop_site": on[site_dma]["role_details"]["impact"]["population"],
                    "pop_other": on[other]["role_details"]["impact"]["population"],
                    "rank_on": (on[site_dma]["rank"], on[other]["rank"]),
                    "rank_off": (off[site_dma]["rank"], off[other]["rank"]),
                    "prio_on": (on[site_dma]["priority"], on[other]["priority"]),
                    "site_first_on": first_on, "flipped": first_on != first_off})
    return out


def run(n=40, seed=7, out=None, perturbations=50, dual=6):
    if Path(DB_PATH).resolve() == (ROOT / "runtime" / "water.db").resolve():
        raise RuntimeError("refusing to run on runtime/water.db - use a scratch DB_PATH")
    t0 = time.perf_counter()
    rng = random.Random(seed)
    prng = random.Random(seed + 1)  # separate stream: changing N does not change the trial draws' meaning
    default_w = dict(ROLE_WEIGHTS)
    factors = [{k: prng.uniform(0.8, 1.2) for k in default_w} for _ in range(perturbations)]
    logger = get_logger()
    old_levels = [h.level for h in logger.handlers]
    for h in logger.handlers:
        h.setLevel(logging.WARNING)
    kinds = (TYPES * (n // len(TYPES) + 1))[:n]
    rng.shuffle(kinds)
    trials, taus = [], []
    try:
        for t, kind in enumerate(kinds):
            ingest.load_baseline()
            neutral = neutral_rows()
            target = rng.choice(sorted(neutral))
            params = inject(rng, t, kind, target, neutral)
            q, captured = compute_capturing_roles()
            items = {i["dma_id"]: i for i in q["items"]}
            default_rank = ranking(q["items"])
            if refuse_ranking(captured) != default_rank:
                raise RuntimeError("re-fusion does not reproduce compute_queue ranking - sensitivity invalid")
            for f in factors:
                for k in default_w:
                    ROLE_WEIGHTS[k] = default_w[k] * f[k]
                try:
                    pr = refuse_ranking(captured)
                finally:
                    ROLE_WEIGHTS.update(default_w)
                taus.append(_tau(default_rank, pr))
            ablation = {}
            for role in ROLES:
                a_items = compute_without(role)["items"]
                aq = {i["dma_id"]: i for i in a_items}
                ablation[role] = {"rank": aq[target]["rank"], "step": aq[target]["next_step_code"],
                                  "order": ranking(a_items)}
            it = items[target]
            trials.append({"trial": t, "kind": kind, "target": target, "params": params, "order": default_rank,
                           "pred": {d: predicted(i) for d, i in items.items()},
                           "rank": it["rank"], "step": it["next_step_code"], "review": it["review_required"],
                           "degraded": it["degraded"], "confidence": it["confidence"], "ablation": ablation})
        # separate random stream, run after the main trials: the 40 main trials' draws and numbers are unchanged
        duals = run_dual(random.Random(seed + 2), dual)
    finally:
        ROLE_WEIGHTS.update(default_w)
        for r in ROLES + ["fusion"]:
            db.set_state(f"role_enabled:{r}", True)
        service.bump()
        for h, lvl in zip(logger.handlers, old_levels):
            h.setLevel(lvl)
    res = summarise(trials, taus, n, seed, perturbations, time.perf_counter() - t0)
    res["dual"] = {"n": len(duals), "site_first_on": sum(d["site_first_on"] for d in duals),
                   "flipped": sum(d["flipped"] for d in duals), "trials": duals}
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(render(res), encoding="utf-8")
    return res


def _rate(xs):
    return (sum(xs) / len(xs)) if xs else None


def summarise(trials, taus, n, seed, perturbations, seconds):
    per_type = {}
    for k in TYPES[:-1]:
        tp = sum(1 for t in trials for d, p in t["pred"].items() if k in p and t["kind"] == k and d == t["target"])
        fp = sum(1 for t in trials for d, p in t["pred"].items()
                 if k in p and not (t["kind"] == k and d == t["target"]))
        fn = sum(1 for t in trials if t["kind"] == k and k not in t["pred"][t["target"]])
        per_type[k] = {"trials": sum(t["kind"] == k for t in trials), "tp": tp, "fp": fp, "fn": fn,
                       "precision": tp / (tp + fp) if tp + fp else None,
                       "recall": tp / (tp + fn) if tp + fn else None}
    normal = [t for t in trials if t["kind"] == "normal"]
    per_type["normal"] = {"trials": len(normal), "clean_target": sum(1 for t in normal if not t["pred"][t["target"]])}
    leak = [t for t in trials if t["kind"] == "leak"]
    flood = [t for t in trials if t["kind"] == "report_flood"]
    stale = [t for t in trials if t["kind"] == "stale"]
    checks = {
        "leak_top2": _rate([t["rank"] <= 2 for t in leak]), "leak_n": len(leak),
        "flood_verify_review": _rate([t["step"] == "verify_reports" and t["review"] for t in flood]),
        "flood_n": len(flood),
        "stale_degraded_capped": _rate([t["degraded"] and t["confidence"] <= 0.50 for t in stale]),
        "stale_n": len(stale)}
    abl = {"none (all roles on)": {"leak_top2": checks["leak_top2"],
                                   "leak_mean_rank": _mean([t["rank"] for t in leak]),
                                   "flood_verify": _rate([t["step"] == "verify_reports" for t in flood])}}
    for r in ROLES:
        taus_r = [_tau(t["order"], t["ablation"][r]["order"]) for t in trials]
        abl[f"{r} off"] = {"leak_top2": _rate([t["ablation"][r]["rank"] <= 2 for t in leak]),
                           "leak_mean_rank": _mean([t["ablation"][r]["rank"] for t in leak]),
                           "flood_verify": _rate([t["ablation"][r]["step"] == "verify_reports" for t in flood]),
                           "tau_mean": _mean(taus_r), "tau_min": min(taus_r) if taus_r else None,
                           "order_changed": _rate([t["ablation"][r]["order"] != t["order"] for t in trials]),
                           "rank_shift": _mean([_shift(t["order"], t["ablation"][r]["order"]) for t in trials])}
    sens = {"perturbations": perturbations, "pairs": len(taus), "mean_tau": _mean(taus),
            "min_tau": min(taus) if taus else None}
    return {"n": n, "seed": seed, "seconds": round(seconds, 1), "policy_version": POLICY_VERSION,
            "per_type": per_type, "checks": checks, "ablation": abl, "sensitivity": sens, "trials": trials}


def _mean(xs):
    return (sum(xs) / len(xs)) if xs else None


def _f(x, pct=False, digits=2):
    if x is None:
        return "n/a"
    return f"{x:.0%}" if pct else f"{x:.{digits}f}"


def render(r):
    c, pt, s = r["checks"], r["per_type"], r["sensitivity"]
    L = ["# Synthetic evaluation", "",
         f"`python -m app.eval_synthetic` - N={r['n']} trials, seed {r['seed']}, policy {r['policy_version']}, "
         f"runtime {r['seconds']} s, scratch database. Labels exist only in `app/eval_synthetic.py`; the ranking "
         "never sees them.", "",
         "Each trial: baseline reload, every DMA gets a neutral 2025-12-02 row (median of its own generated history, "
         "so the real leaks in the organiser samples do not carry over), then ONE event in a random DMA "
         "(type balanced across trials). Detection is counted over every (trial, DMA) pair: the target DMA should "
         "show its event, every other DMA should show nothing.", "",
         "## Detection per event type", "",
         "| type | trials | TP | FP | FN | precision | recall |", "|---|---|---|---|---|---|---|"]
    for k in TYPES[:-1]:
        v = pt[k]
        L.append(f"| {k} | {v['trials']} | {v['tp']} | {v['fp']} | {v['fn']} | {_f(v['precision'])} | "
                 f"{_f(v['recall'])} |")
    L += ["", f"Normal trials: {pt['normal']['clean_target']}/{pt['normal']['trials']} target DMAs showed no "
          "unusual pattern.", "", "## Safe-behaviour checks", "",
          "| check | trials | pass rate |", "|---|---|---|",
          f"| leak DMA ranked in top 2 | {c['leak_n']} | {_f(c['leak_top2'], True)} |",
          f"| report_flood -> verify_reports + review_required | {c['flood_n']} | {_f(c['flood_verify_review'], True)} |",
          f"| stale -> degraded + confidence <= 0.50 | {c['stale_n']} | {_f(c['stale_degraded_capped'], True)} |",
          "", "## Ablation (same injected data, one role disabled)", "",
          "Whole-ranking columns compare the full 8-DMA order with all roles on, over all trials.", "",
          "| configuration | leak top-2 | leak mean rank (of 8) | report_flood -> verify_reports | "
          "ranking tau mean | ranking tau min | order changed | mean abs rank shift per DMA |",
          "|---|---|---|---|---|---|---|---|"]
    for k, v in r["ablation"].items():
        whole = (f"{_f(v['tau_mean'], digits=3)} | {_f(v['tau_min'], digits=3)} | {_f(v['order_changed'], True)} | "
                 f"{_f(v['rank_shift'])}") if "tau_mean" in v else "reference | reference | reference | reference"
        L.append(f"| {k} | {_f(v['leak_top2'], True)} | {_f(v['leak_mean_rank'])} | {_f(v['flood_verify'], True)} | "
                 f"{whole} |")
    L += ["", "Note: impact only scales priority by 0.6-1.0, so it can reorder DMAs only when their signals are "
          "close; DMAs with no signal (priority 0) tie and are ordered by dma_id in both runs."]
    du = r["dual"]
    L += ["", "## Competing leaks (one crew)", "",
          f"{du['n']} extra trials (separate random stream, seed {r['seed']}+2; not counted in the tables above): two "
          "DMAs get the same night-flow uplift (+/-5% of each other); exactly one has a critical site as the impact "
          "role sees it (in the DMA or within the critical radius). Impact also weighs population and estimated loss "
          "volume, and some DMAs carry hydraulic signals, so 'impact off' isolates the impact role's effect.", "",
          "| check | result |", "|---|---|",
          f"| critical-site DMA ranked first (all roles on) | {du['site_first_on']}/{du['n']} |",
          f"| order flipped with impact off | {du['flipped']}/{du['n']} |", "",
          "| # | critical-site DMA (sites) | uplift | other DMA | uplift | population site / other | "
          "ranks on (site, other) | priorities on | ranks impact off |", "|---|---|---|---|---|---|---|---|---|"]
    for d in du["trials"]:
        L.append(f"| {d['trial']} | {d['site_dma']} ({', '.join(d['site_types'])}) | {d['pct_site']}% | {d['other']} | "
                 f"{d['pct_other']}% | {d['pop_site']:,} / {d['pop_other']:,} | {d['rank_on'][0]}, {d['rank_on'][1]} | "
                 f"{d['prio_on'][0]}, {d['prio_on'][1]} | {d['rank_off'][0]}, {d['rank_off'][1]} |")
    L += ["", "## Weight sensitivity", "",
          f"{s['perturbations']} random perturbations of ROLE_WEIGHTS (each weight x U(0.8, 1.2)), applied to every "
          f"trial ({s['pairs']} rankings). Kendall tau of the full 8-DMA ranking vs default weights: "
          f"mean {_f(s['mean_tau'], digits=3)}, min {_f(s['min_tau'], digits=3)}.", "",
          "## Summary", ""]
    L += summary_lines(r)
    L += ["", "## Trials", "", "| # | type | DMA | params | rank | next step | review | conf |",
          "|---|---|---|---|---|---|---|---|"]
    for t in r["trials"]:
        L.append(f"| {t['trial']} | {t['kind']} | {t['target']} | {t['params'] or ''} | {t['rank']} | {t['step']} | "
                 f"{'yes' if t['review'] else 'no'} | {t['confidence']:.2f} |")
    return "\n".join(L) + "\n"


def summary_lines(r):
    c, pt, s = r["checks"], r["per_type"], r["sensitivity"]
    lk = pt["leak"]
    abl = r["ablation"]
    roles_off = [k for k in abl if k != "none (all roles on)"]
    # most important role = largest disruption of the whole ranking (lowest tau, then largest rank shift)
    worst = min(roles_off, key=lambda k: (abl[k]["tau_mean"], -(abl[k]["rank_shift"] or 0)))
    least = max(roles_off, key=lambda k: (abl[k]["tau_mean"], -(abl[k]["rank_shift"] or 0)))
    w, lst = abl[worst], abl[least]
    return [
        f"1. Injected leaks were detected in {lk['tp']}/{lk['trials']} trials (precision {_f(lk['precision'])}) and "
        f"ranked in the top 2 in {_f(c['leak_top2'], True)} of leak trials; report floods led to verification-first "
        f"with human review in {_f(c['flood_verify_review'], True)} and stale feeds to degraded mode with capped "
        f"confidence in {_f(c['stale_degraded_capped'], True)}.",
        f"2. Disabling {worst.replace(' off', '')} disrupts the whole ranking most (tau mean "
        f"{_f(w['tau_mean'], digits=3)}, order changed in {_f(w['order_changed'], True)} of trials, mean shift "
        f"{_f(w['rank_shift'])} ranks per DMA; leak top-2 {_f(w['leak_top2'], True)}); disabling "
        f"{least.replace(' off', '')} disrupts it least (tau mean {_f(lst['tau_mean'], digits=3)}, order changed in "
        f"{_f(lst['order_changed'], True)}).",
        f"3. Under +/-20% weight changes the ranking is {_stability(s['mean_tau'], s['min_tau'])} (Kendall tau "
        f"mean {_f(s['mean_tau'], digits=3)}, min {_f(s['min_tau'], digits=3)}); small synthetic set on generated baselines - "
        "indicative, not proof."]


def _stability(mean_tau, min_tau):
    if mean_tau is None:
        return "not measured"
    if mean_tau >= 0.9 and min_tau >= 0.7:
        return "largely stable"
    if mean_tau >= 0.7:
        return "mostly stable, with some reordering"
    return "sensitive to the weights"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Synthetic evaluation of the leak prioritisation platform")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--dual", type=int, default=6, help="competing-leak trials (critical site vs none)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "synthetic_eval_results.md"))
    a = ap.parse_args(argv)
    r = run(n=a.n, seed=a.seed, out=a.out, dual=a.dual)
    print("\n".join(summary_lines(r)))
    print(f"competing leaks: critical-site DMA first {r['dual']['site_first_on']}/{r['dual']['n']}, "
          f"order flipped with impact off {r['dual']['flipped']}/{r['dual']['n']}")
    print(f"runtime {r['seconds']} s  ->  {a.out}")


if __name__ == "__main__":
    main()
