"""Template explanations (EN + Bangla) built ONLY from stored evidence fields. No LLM, no invented readings."""
from .. import db

BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
CONF_BN = {"high": "উচ্চ", "medium": "মাঝারি", "low": "কম"}
STEP_BN = {
    "acoustic_verify": "খননের আগে শব্দ শনাক্তকারী যন্ত্র দিয়ে মাঠে গিয়ে পাইপে লিক আছে কি না যাচাই করা",
    "verify_reports": "দল পাঠানোর আগে অভিযোগকারীদের সাথে যোগাযোগ করে ও সরেজমিনে যাচাই করা",
    "billing_review": "বিলিং ব্যাচ ও মিটারের তথ্য পর্যালোচনা করা; মাঠে দল পাঠানোর প্রয়োজন নেই",
    "pressure_check": "এলাকার পানির চাপ পরীক্ষা করা",
    "monitor": "পরবর্তী রিডিং পর্যবেক্ষণ করা",
}


def bn(x):
    return str(x).translate(BN_DIGITS)


def _area_bn(dma_id):
    for g in db.q("SELECT aliases FROM landmark_gazetteer WHERE dma_id=?", (dma_id,)):
        for a in (g["aliases"] or "").split("|"):
            if any("ঀ" <= ch <= "৿" for ch in a):
                return a
    return dma_id


def bangla_alert(item, roles):
    t = (roles.get("temporal") or {}).get("data", {})
    r = (roles.get("reports") or {}).get("data", {})
    h = (roles.get("hydraulic") or {}).get("data", {})
    parts = []
    if r.get("raw_6h"):
        parts.append(f"{_area_bn(item['dma_id'])} এলাকায় গত ৬ ঘণ্টায় পানির সমস্যা নিয়ে {bn(r['raw_6h'])}টি অভিযোগ "
                     f"এসেছে (একই অভিযোগ বাদ দিলে {bn(r['unique_clusters'])}টি)।")
    if "billing_artifact" in item["patterns"]:
        parts.append(f"{item['dma_id']} এলাকায় মিটারকৃত ব্যবহার হঠাৎ বেড়েছে কিন্তু সরবরাহ বাড়েনি; "
                     "এটি সম্ভবত বিলিং ব্যাচের কারণে, পাইপ লিক নয়।")
    elif t.get("night_flow_pct") is not None and t["night_flow_pct"] >= 5:
        parts.append(f"{item['dma_id']} এলাকায় রাতে পানির প্রবাহ স্বাভাবিকের চেয়ে {bn(round(t['night_flow_pct']))}% বেশি।")
    if h.get("feed_status") in ("stale", "offline"):
        parts.append(f"পানির চাপ মাপার সেন্সর থেকে তথ্য আসতে {bn(h.get('feed_delay_min', '?'))} মিনিট দেরি হচ্ছে।")
    parts.append(f"তাই এই মূল্যায়নের ওপর আস্থা {CONF_BN[item['confidence_label']]}।")
    parts.append(f"পরবর্তী নিরাপদ পদক্ষেপ: {STEP_BN[item['next_step_code']]}।")
    return " ".join(parts)


def english_summary(item):
    ev = "; ".join(e["text"] for e in item["evidence"][:4])
    return (f"PRIORITY CASE: {item['dma_id']} | Rank #{item['rank']} | Pattern: {item['headline']} | "
            f"Evidence: {ev} | Next step: {item['next_step']} | Confidence: {item['confidence_label']} "
            f"({item['confidence']:.2f})" + (f" | Caveat: {item['caveats'][0]}" if item["caveats"] else ""))
