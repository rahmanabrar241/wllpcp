"""Role 3 - Citizen reports (BN / EN / Banglish).
  1. normalise (NFKC, Bangla digits -> ASCII, lowercase, punctuation)
  2. language re-detection (script + Banglish lexicon; fixes Banglish labelled 'en')
  3. DMA resolution: valid dma_id_hint -> gazetteer alias match -> nearest centroid (<=1.5 km) -> review
     ('Mirpur' alone or multi-DMA matches are flagged for review, never guessed)
  4. complaint type via a small BN/EN/Banglish lexicon
  5. de-duplication: explicit duplicate_of + char-n-gram TF-IDF cosine (same DMA, within 3 h) -> union-find clusters
  6. viral dampening: score uses UNIQUE clusters, social-only clusters count 0.5, so a repeated post is not truth"""
import math
import re
import unicodedata
from datetime import timedelta

from .. import db
from ..config import REPORT_CONTEXT_H, REPORT_WINDOW_H
from ..ingest import parse_ts

BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
BANGLISH = {"pani", "kom", "nai", "nei", "e", "er", "te", "matro", "ase", "ashe", "na", "ekdom", "chap",
            "bhai", "khub", "ar", "theke", "jonno", "pacchi", "pachi", "ache", "nai", "shob", "shudhu"}
TYPE_LEXICON = {
    "visible_leak": ["leak", "burst", "লিক", "ফেটে", "pipe fata", "pani porche", "রাস্তায় পানি", "overflow"],
    "no_water": ["no water", "dry", "পানি নেই", "পানি আসে না", "pani nai", "pani nei", "pani ashe na"],
    "low_pressure": ["low pressure", "pressure", "চাপ", "kom", "কম", "trickle", "matro"],
}
SIM_THRESHOLD = 0.55
DEDUP_WINDOW_H = 3


def norm(text):
    t = unicodedata.normalize("NFKC", text or "").translate(BN_DIGITS).lower()
    t = re.sub(r"[\-_,.;:!?।()\"'/]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def detect_language(text):
    has_bn = bool(re.search(r"[ঀ-৿]", text or ""))
    has_lat = bool(re.search(r"[A-Za-z]", text or ""))
    if has_bn and has_lat:
        return "mixed"
    if has_bn:
        return "bn"
    toks = set(norm(text).split())
    return "banglish" if toks & BANGLISH else "en"


def complaint_type(t):
    for k, kws in TYPE_LEXICON.items():
        if any(kw in t for kw in kws):
            return k
    return "other"


def _gazetteer():
    g = []
    for r in db.q("SELECT * FROM landmark_gazetteer"):
        for a in [r["landmark"]] + (r["aliases"] or "").split("|"):
            a = norm(a)
            if a:
                g.append((a, r["dma_id"], r["landmark_id"]))
    g.sort(key=lambda x: -len(x[0]))
    return g


def _haversine(lat1, lon1, lat2, lon2):
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def resolve(report, gaz, masters):
    text = norm(report["text"]) + " " + norm(report["landmark"] or "")
    matched = {}
    for alias, dma, lm in gaz:
        if re.search(r"(?<![\wঀ-৿])" + re.escape(alias) + r"(?![\wঀ-৿])", text) or \
                (len(alias) >= 4 and alias in text):
            matched.setdefault(dma, lm)
    hint = report["dma_id_hint"]
    if hint and hint in masters:
        if matched and hint not in matched:
            return hint, "hint_conflicts_gazetteer", True
        return hint, "hint", False
    if len(matched) == 1:
        return next(iter(matched)), "gazetteer", False
    if len(matched) > 1:
        return None, "ambiguous_landmark", True
    if report["lat"] is not None and report["lon"] is not None:
        best = min(((_haversine(report["lat"], report["lon"], m["centroid_lat"], m["centroid_lon"]), d)
                    for d, m in masters.items()), default=None)
        if best and best[0] <= 1500:
            return best[1], "nearest_centroid", False
    return None, "unresolved", True


def enrich_all(as_of):
    """Resolve, type and cluster every report up to as_of. Returns list of enriched reports."""
    asof_s = as_of.isoformat().replace("+00:00", "Z")
    reps = db.q("SELECT * FROM citizen_reports WHERE ts<=? ORDER BY ts", (asof_s,))
    masters = {m["dma_id"]: m for m in db.q("SELECT * FROM dma_master")}
    gaz = _gazetteer()
    for r in reps:
        r["dma_id"], r["resolve_method"], r["needs_review"] = resolve(r, gaz, masters)
        r["norm"] = norm(r["text"])
        r["detected_language"] = detect_language(r["text"])
        r["language_corrected"] = (r["language"] == "en" and r["detected_language"] == "banglish")
        r["complaint_type"] = complaint_type(r["norm"])
    # union-find clustering
    parent = {r["report_id"]: r["report_id"] for r in reps}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for r in reps:
        if r["duplicate_of"] and r["duplicate_of"] in parent:
            union(r["report_id"], r["duplicate_of"])
    if len(reps) >= 2:
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.metrics.pairwise import cosine_similarity
            X = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4)).fit_transform([r["norm"] for r in reps])
            S = cosine_similarity(X)
            for i in range(len(reps)):
                for j in range(i + 1, len(reps)):
                    a, b = reps[i], reps[j]
                    if a["dma_id"] and a["dma_id"] == b["dma_id"] and S[i, j] >= SIM_THRESHOLD and \
                            abs((parse_ts(a["ts"]) - parse_ts(b["ts"])).total_seconds()) <= DEDUP_WINDOW_H * 3600:
                        union(a["report_id"], b["report_id"])
                        a.setdefault("sim_links", []).append((b["report_id"], round(float(S[i, j]), 2)))
        except Exception:
            pass
    for r in reps:
        r["cluster_id"] = find(r["report_id"])
    return reps


def run(dma_ids, as_of, enriched=None):
    reps = enriched if enriched is not None else enrich_all(as_of)
    out = {}
    for d in dma_ids:
        o = {"role": "reports", "available": True, "score": 0.0, "confidence": 0.3, "patterns": [],
             "evidence": [], "caveats": [], "data": {}}
        ctx = [r for r in reps if r["dma_id"] == d and as_of - parse_ts(r["ts"]) <= timedelta(hours=REPORT_CONTEXT_H)]
        win = [r for r in ctx if as_of - parse_ts(r["ts"]) <= timedelta(hours=REPORT_WINDOW_H)]
        clusters = {}
        for r in ctx:
            clusters.setdefault(r["cluster_id"], []).append(r)
        eff = 0.0
        for members in clusters.values():
            social_only = all(m["channel"] == "social" for m in members)
            recency = 1.0 if any(m in win for m in members) else 0.5
            eff += (0.5 if social_only else 1.0) * recency
        types = {}
        for r in ctx:
            types[r["complaint_type"]] = types.get(r["complaint_type"], 0) + 1
        social_share = (sum(1 for r in ctx if r["channel"] == "social") / len(ctx)) if ctx else 0.0
        channels = sorted({r["channel"] for r in ctx})
        o["data"] = {"raw_6h": len(win), "raw_24h": len(ctx), "unique_clusters": len(clusters),
                     "effective_weight": round(eff, 2), "social_share": round(social_share, 2),
                     "channels": channels, "complaint_types": types,
                     "report_ids": [r["report_id"] for r in ctx]}
        if ctx:
            o["score"] = round(1 - math.exp(-eff / 3), 3)
            o["evidence"].append(f"{len(win)} reports in {REPORT_WINDOW_H} h ({len(ctx)} in 24 h) -> "
                                 f"{len(clusters)} unique after de-dup, effective weight {eff:.1f} "
                                 f"(social-only clusters x0.5)")
            o["evidence"].append(f"Channels: {', '.join(channels)}; types: "
                                 + ", ".join(f"{k}={v}" for k, v in types.items()))
            if len(ctx) >= 2 * max(1, len(clusters)) or (len(ctx) >= 5 and social_share >= 0.6):
                o["patterns"].append("report_flood")
                o["caveats"].append(f"Report flood: {len(ctx)} raw vs {len(clusters)} unique; "
                                    f"{social_share:.0%} social - volume is not proof")
            if types.get("visible_leak"):
                o["patterns"].append("visible_leak_reported")
            o["patterns"].append("report_cluster")
            resolved_ok = sum(1 for r in ctx if not r["needs_review"]) / len(ctx)
            o["confidence"] = round(max(0.2, min(0.85, 0.85 * resolved_ok * (1 - 0.4 * social_share)
                                                 + 0.1 * (len(channels) - 1))), 3)
        else:
            o["caveats"].append("No recent citizen reports (absence is weak evidence)")
        out[d] = o
    return out
