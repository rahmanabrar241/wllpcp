"""Operator UI (Streamlit). Talks only to the API. If the API is down it shows the last good queue read-only."""
import json
import os
from datetime import datetime, timedelta, timezone

import altair as alt
import pandas as pd
import pydeck as pdk
import requests
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
st.set_page_config(page_title="NRW Leak Command", layout="wide")


def api(method, path, **kw):
    try:
        r = requests.request(method, f"{API}{path}", timeout=15, **kw)
        if r.status_code >= 400:
            return None, f"{r.status_code}: {r.json().get('detail', r.text) if r.headers.get('content-type','').startswith('application/json') else r.text}"
        return (r.json() if "json" in r.headers.get("content-type", "") else r.text), None
    except requests.RequestException as e:
        return None, f"API unreachable: {e.__class__.__name__}"


def act(method, path, done, **kw):
    """Operator action that changes data. On success, keep the outcome messages and rerun the script so the queue,
    cases and audit are fetched AFTER the change (Streamlit draws top-down). The section selector lives in
    session_state["nav"], so the operator stays in the same section after the rerun. On error, show it in place and do not rerun."""
    res, err = api(method, path, **kw)
    if err:
        if err.startswith("409:"):  # a case rule refused the action; nothing was changed
            st.error(f"Not applied (409 conflict) - {err[4:].strip()}")
            if "override_reason" in err:
                st.info("This crew breaks a crew rule (listed above). Pick another crew, or enter an "
                        "Override reason to assign anyway - the reason is saved in the audit trail.")
        else:
            st.error(err)
        return
    st.session_state["flash"] = done(res)
    st.rerun()


CONF_COLOR = {"high": "🟢", "medium": "🟡", "low": "🔴"}
BST = timezone(timedelta(hours=6), "BST")  # Bangladesh Standard Time, no daylight saving
BAR_COLOR = "#2a78d6"  # single-series blue; >= 3:1 on Streamlit light (#ffffff) and dark (#0e1117) backgrounds
REVIEW_TINT = "background-color: rgba(250, 178, 25, 0.18)"  # pale warning amber; rows also say "Needs review"


STEP_SHORT = {"acoustic_verify": "Acoustic verify", "verify_reports": "Verify reports",
              "billing_review": "Billing review", "pressure_check": "Pressure check", "monitor": "Monitor"}


def short_step(item, mode):
    if mode == "fallback":
        return "Manual review"
    s = STEP_SHORT.get(item.get("next_step_code"), item.get("next_step", ""))
    return f"Provisional: {s.lower()}" if item.get("degraded") and item.get("next_step_code") != "monitor" else s


def clock_text(iso_utc):
    t = datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    return f"{t:%Y-%m-%d %H:%M} UTC · {t.astimezone(BST):%Y-%m-%d %H:%M} BST (UTC+6)"

# ---------------- sidebar ----------------
st.sidebar.title("NRW Command")
# Fixed synthetic demo users (no free text): the choice sets the role, and the audit trail records who AND which role.
DEMO_USERS = {"Rahim · Control room coordinator": ("coordinator.rahim", "Control room coordinator", "coordinator"),
              "Sadia · Control room coordinator": ("coordinator.sadia", "Control room coordinator", "coordinator"),
              "Karim · Crew / leak detection lead": ("crewlead.karim", "Crew / leak detection lead", "crewlead"),
              "Nadia · NRW analyst": ("analyst.nadia", "NRW analyst", "analyst")}
user, role, role_short = DEMO_USERS[st.sidebar.selectbox("Signed in as (demo user)", list(DEMO_USERS))]
st.sidebar.caption("Synthetic demo users; no login in this prototype.")
actor = f"{user} ({role_short})"
lang = st.sidebar.radio("Alert language", ["English", "বাংলা"], horizontal=True)
health, herr = api("GET", "/health")
if herr:
    st.sidebar.error(f"API: {herr}")
else:
    st.sidebar.markdown(f"**API** {'🟢' if health['status']=='ok' else '🟠'} {health['status']}  \n"
                        f"**Data clock (UTC)** {health['as_of']}  \n"
                        f"**Ingest** {health['global_ingest_status']}  \n"
                        f"**Policy** {health['policy_version']}")
    for s in health.get("sensors", []):
        icon = {"live": "🟢", "stale": "🟠", "offline": "🔴"}.get(s["feed_status"], "⚪")
        st.sidebar.caption(f"{icon} {s['sensor_id']} ({s['dma_id']}) {s['feed_status']} · last live {s['last_live_at']}")

queue, qerr = api("GET", "/queue?full=true")
if qerr:
    if "last_queue" in st.session_state:
        queue = st.session_state["last_queue"]
        st.error(f"{qerr} — showing LAST KNOWN queue (read-only). Do not dispatch from this view.")
    else:
        st.error(qerr)
        st.stop()
else:
    st.session_state["last_queue"] = queue

# ---------------- header: title + KPI cards + data clock ----------------
st.title("Water Loss & Leak Prioritization")
clock_iso = (health or {}).get("as_of") or queue.get("as_of")
q_items = queue.get("items", [])
all_cases, _ = api("GET", "/cases")
kpi = st.columns(5)
kpi[0].metric("DMAs needing review", f"{sum(1 for i in q_items if i['review_required'])} / {len(q_items)}",
              border=True)
kpi[1].metric("Degraded DMAs", sum(1 for i in q_items if i.get("degraded")), border=True)
kpi[2].metric("Open cases", sum(1 for c in all_cases if c["status"] not in ("resolved", "closed"))
              if all_cases is not None else "n/a", border=True)
kpi[3].metric("Ingest status", str(queue.get("global_ingest_status", "unknown")).upper(), border=True)
kpi[4].metric("Data clock", f"{datetime.fromisoformat(clock_iso.replace('Z', '+00:00')):%d %b %H:%M} UTC"
              if clock_iso else "n/a", border=True)
st.caption((f"Data clock {clock_text(clock_iso)}" + (" (last known)" if herr else "") + ". " if clock_iso else "")
           + "Data clock = time of the latest ingested reading; ranking, ages and 'last live' times are relative to it. "
           "Audit times for human actions (open case, assign, acknowledge, ...) are wall-clock UTC - when the operator "
           "clicked - so they are later than the data clock. Rows imported from work orders keep the work order's time.")

# banners
if queue.get("mode") == "fallback":
    st.error("FALLBACK RANKER ACTIVE — intelligence/fusion unavailable. All items need manual review.")
if queue.get("stale_snapshot"):
    st.warning(f"Serving stored snapshot: {queue.get('snapshot_reason')}")
if queue.get("global_ingest_status") != "ok":
    st.warning(f"Ingest status: **{queue['global_ingest_status'].upper()}** — affected DMAs run in degraded mode "
               "(confidence capped, no high certainty).")
bad_roles = {k: v for k, v in queue.get("role_status", {}).items() if v != "ok"}
if bad_roles:
    st.warning("Role gap: " + "; ".join(f"**{k}** {v}" for k, v in bad_roles.items()))
for level, msg in st.session_state.pop("flash", []):  # outcome of the action that triggered this rerun
    getattr(st, level)(msg)

# Section navigation. st.tabs forgets the selected tab on st.rerun() (it jumped back to the first tab after every
# action), so the section lives in session_state["nav"] and only the active section is drawn.
SECTIONS = ["Priority queue", "Cases", "Ingest & scenarios", "Ops & resilience"]
st.session_state.setdefault("nav", SECTIONS[0])


def _keep_section():
    """Clicking the already-selected section would deselect it (None); keep the last section instead."""
    if st.session_state.get("nav") not in SECTIONS:
        st.session_state["nav"] = st.session_state.get("nav_last", SECTIONS[0])
    st.session_state["nav_last"] = st.session_state["nav"]


nav = st.segmented_control("Section", SECTIONS, key="nav", on_change=_keep_section, label_visibility="collapsed")
if nav not in SECTIONS:
    nav = st.session_state.get("nav_last", SECTIONS[0])
items = queue["items"]
stale = bool(queue.get("stale_snapshot"))  # read-only snapshot: the API blocks new cases and assignments

# ---------------- queue ----------------
if nav == "Priority queue":
    rows, full_rows = [], []
    for i in items:
        flags = (["Needs review"] if i["review_required"] else []) + (["🟠 Degraded"] if i.get("degraded") else [])
        rows.append({"Rank": i["rank"], "DMA": i["dma_id"], "Area": i["dma_name"], "Priority": i["priority"],
                     "Confidence": f"{CONF_COLOR[i['confidence_label']]} {i['confidence_label']} ({i['confidence']:.2f})",
                     "Flags": " · ".join(flags), "Next step": short_step(i, queue.get("mode"))})
        full_rows.append({"Rank": i["rank"], "DMA": i["dma_id"], "Pattern": i["headline"],
                          "Next step (full)": i["next_step"], "Crew suggestion": i.get("crew_note") or "",
                          "Case": f"{i['case']['case_id']} ({i['case']['status']}, {i['case']['owner'] or 'unowned'})"
                          if i.get("case") else "—"})
    st.caption(f"Data clock {queue['as_of']} · computed {queue['computed_at']} · mode {queue['mode']} · "
               "ranking = signal (temporal 0.45, hydraulic 0.30, reports 0.25, confidence-weighted) × impact multiplier")
    qdf = pd.DataFrame(rows)
    st.dataframe(qdf.style.apply(lambda r: [REVIEW_TINT if "Needs review" in r["Flags"] else ""] * len(r), axis=1)
                 if not qdf.empty else qdf, hide_index=True, width="stretch",
                 column_config={"Rank": st.column_config.NumberColumn(width="small"),
                                "Priority": st.column_config.ProgressColumn("Priority", min_value=0, max_value=100,
                                                                            format="%.1f"),
                                "Flags": st.column_config.TextColumn(help="Needs review = a human must confirm before "
                                                                     "any assignment; Degraded = stale/offline data")})
    with st.expander("Full queue details (all columns)"):
        st.dataframe(pd.DataFrame(full_rows), hide_index=True, width="stretch")

    c1, c2 = st.columns([1, 1])
    with c1:
        pts = pd.DataFrame([{"dma": i["dma_id"], "lat": i["lat"], "lon": i["lon"], "priority": i["priority"],
                             "r": 150 + 12 * i["priority"],
                             "color": [200, 40, 40, 180] if i["priority"] >= 40 else
                             ([230, 160, 20, 180] if i["priority"] >= 10 else [40, 140, 80, 160])} for i in items])
        geo, _ = api("GET", "/geo/boundaries")
        sites, _ = api("GET", "/reference/critical_sites")
        layers = [pdk.Layer("ScatterplotLayer", pts, get_position="[lon, lat]", get_radius="r",
                            get_fill_color="color", pickable=True)]
        if geo:
            layers.append(pdk.Layer("GeoJsonLayer", geo, stroked=True, filled=False, get_line_color=[20, 60, 160],
                                    line_width_min_pixels=2))
        if sites:
            layers.append(pdk.Layer("ScatterplotLayer", pd.DataFrame(sites), get_position="[lon, lat]",
                                    get_radius=60, get_fill_color=[30, 90, 200, 220], pickable=True))
        centre = (float(pts["lat"].mean()), float(pts["lon"].mean())) if not pts.empty else (23.78, 90.39)
        st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(latitude=centre[0],
                                                                                longitude=centre[1], zoom=11),
                                 map_style=None, tooltip={"text": "{dma} {name} priority {priority}"}), height=380)
        st.caption("Circles: red = priority 40+, amber = 10-40, green = under 10; size grows with priority. "
                   "Blue dots = critical sites. Outlines = DMA polygons (2 of 8 provided).")
    with c2:
        sel = st.selectbox("Inspect DMA", [f"#{i['rank']} {i['dma_id']} — {i['dma_name']}" for i in items])
        it = items[int(sel.split()[0][1:]) - 1]
        imp = (it.get("role_details") or {}).get("impact") or {}
        band = imp.get("nrw_band_kl_day") or [0, 0]
        impact_txt = "; ".join(
            [f"{s['site_type']} '{s['name']}' {s['distance_m']} m" for s in (imp.get("critical_sites") or [])[:2]]
            + ([f"population ~{imp['population']:,}"] if imp.get("population") else [])
            + ([f"est. loss {band[0]}-{band[1]} kL/day"] if sum(band) else [])) or "—"
        with st.container(border=True):
            st.subheader(f"PRIORITY CASE: {it['dma_id']} | Rank #{it['rank']}")
            st.markdown(
                f"**Pattern:** {it['headline']}  \n"
                f"**Confidence:** {CONF_COLOR[it['confidence_label']]} {it['confidence_label']} "
                f"({it['confidence']:.2f})"
                + (" · **Human review required, no auto-dispatch**" if it["review_required"] else "") + "  \n"
                f"**Evidence:** {'; '.join(e['text'] for e in it['evidence'][:2]) or '—'}  \n"
                f"**Impact:** {impact_txt}  \n"
                f"**Next safe step:** {it['next_step']}"
                + (f"  \n**Crew (suggestion only):** {it['crew_note']}" if it.get("crew_note") else "") + "  \n"
                f"**Caveat{'s' if len(it['caveats']) > 1 else ''}:** {' / '.join(it['caveats']) or 'none'}")
            if it.get("narrative"):
                st.caption(" ".join(it["narrative"]))
            for cf in it.get("conflicts", []):
                st.error("Signals disagree: " + cf)
            if lang == "বাংলা" and it.get("bangla_alert"):
                st.info(it["bangla_alert"])

    if it.get("factors") and "temporal" in it["factors"]:
        with st.container(border=True):
            st.markdown("##### Ranking factors")
            f = it["factors"]
            contrib = pd.DataFrame([{"role": k, "points": v["contribution"]} for k, v in f.items() if k != "impact"])
            fc1, fc2 = st.columns([1, 1])
            with fc1:
                st.altair_chart(alt.Chart(contrib, title=f"Priority points by role — {it['dma_id']}").mark_bar(
                    color=BAR_COLOR, cornerRadiusEnd=4, size=18).encode(
                    x=alt.X("points:Q", title="priority points"), y=alt.Y("role:N", sort=None, title=None),
                    tooltip=["role", "points"]), width="stretch", height=150)
                st.caption("Bars add up to the priority (± rounding) unless rule R8 (recently repaired) halved it. "
                           "A disabled role adds 0.")
            with fc2:
                fac = pd.DataFrame([{"role": k, "score": v["score"], "confidence": v["confidence"],
                                     "weight": v["weight"], "contribution": v["contribution"],
                                     "available": v["available"]} for k, v in f.items() if k != "impact"])
                st.dataframe(fac, hide_index=True, width="stretch")
                st.caption(f"Impact multiplier {f['impact']['multiplier']} (impact score {f['impact']['score']}). "
                           f"Policy rules fired: {', '.join(it['policy_trace']) or 'none'} · {it['policy_version']}")
    e1, e2, e3 = st.columns(3)
    with e1.container(border=True):
        st.markdown("##### Evidence (inspectable)\n" + "\n".join(f"- `{e['role']}` {e['text']}" for e in it["evidence"]))
    with e2.container(border=True):
        st.markdown("##### Alternatives considered\n" + "\n".join(f"- {a}" for a in it.get("alternatives") or ["—"]))
    with e3.container(border=True):
        st.markdown("##### Humans still decide\n" + "\n".join(f"- {h}" for h in it.get("human_decides") or ["—"]))

    detail, _ = api("GET", f"/dma/{it['dma_id']}")
    if detail:
        m = pd.DataFrame(detail["metrics"])
        if not m.empty:
            m["ts"] = pd.to_datetime(m["ts"])
            m["generated"] = m["source"].str.startswith("generated")
            m["apparent_loss_kl"] = m["inflow_kl"] - m["metered_consumption_kl"]
            with st.container(border=True):
                st.markdown("##### Night flow & apparent loss (generated history labelled)")
                t1, t2 = st.columns(2)
                t1.line_chart(m.set_index("ts")[["night_flow_kl_h"]], height=220)
                t2.line_chart(m.set_index("ts")[["apparent_loss_kl"]], height=220)
                st.caption(f"{int(m['generated'].sum())} generated rows (source=generated:history-v1), "
                           f"{int((~m['generated']).sum())} real/scenario rows.")
        if detail["reports"]:
            with st.container(border=True):
                st.markdown("##### Citizen reports (de-duplicated clusters)")
                st.dataframe(pd.DataFrame(detail["reports"])[["report_id", "ts", "channel", "text", "language",
                                                              "detected_language", "resolve_method", "complaint_type",
                                                              "cluster_id", "needs_review"]],
                             hide_index=True, width="stretch")
    if it.get("case"):
        st.info(f"Open case {it['case']['case_id']} — status {it['case']['status']}, owner {it['case']['owner']}")
    if stale:
        st.caption("Open new case is disabled: the queue is a read-only snapshot (live ranking unavailable).")
    if st.button(f"Open new case for {it['dma_id']}", disabled=(role == "Crew / leak detection lead" or stale)):
        act("POST", "/cases", lambda r: [("success", f"Created {r['case_id']}")],
            json={"dma_id": it["dma_id"], "actor": actor})

# ---------------- cases ----------------
elif nav == "Cases":
    cs, err = api("GET", "/cases")
    if err:
        st.error(err)
    else:
        st.dataframe(pd.DataFrame(cs)[["case_id", "dma_id", "wo_id", "title", "status", "owner", "assigned_crew",
                                       "updated_at"]], hide_index=True, width="stretch")
        cid = st.selectbox("Case", [c["case_id"] for c in cs])
        case, _ = api("GET", f"/cases/{cid}")
        if case:
            qi = next((i for i in items if i["dma_id"] == case["dma_id"]), None)
            st.markdown(f"**{case['case_id']}** · {case['dma_id']} · status **{case['status']}** · owner "
                        f"**{case['owner'] or 'UNOWNED'}** · crew {case['assigned_crew'] or '—'}  \n"
                        f"Next step: {qi['next_step'] if qi else case['next_step']}")
            if qi and qi["review_required"]:
                st.warning("This DMA is flagged review_required. Assignment needs explicit human review confirmation.")
            moves = [s for s in case["allowed_transitions"] if not (stale and s == "assigned")]
            if stale and "assigned" in case["allowed_transitions"]:
                st.caption("'assigned' is not offered: the queue is a read-only snapshot (live ranking unavailable), "
                           "so new assignments are blocked until live data is back.")
            with st.form("transition"):
                to = st.selectbox("Move to", moves or ["(no transition available)"])
                crews, _ = api("GET", "/reference/crews")
                crew_opts = [""] + [f"{c['crew_id']} | {c['crew_type']} | {c['status']}" for c in (crews or [])]
                owner = st.text_input("Owner (role or person)", value=case["owner"] or "")
                crew = st.selectbox("Crew (optional)", crew_opts, help="Sent only when Move to = assigned.")
                override = st.text_input("Override reason (only if a crew rule is broken)", max_chars=300)
                note = st.text_area("Note")
                ack = st.checkbox("I reviewed the evidence and caveats (human review)")
                if st.form_submit_button("Apply", disabled=not moves):
                    assigning = to == "assigned"
                    act("POST", f"/cases/{cid}/transition", lambda r: [("success", f"{cid} -> {r['status']}")],
                        json={"to_status": to, "actor": actor, "owner": owner or None,
                              "crew_id": crew.split(" | ")[0] if (crew and assigning) else None,
                              "override_reason": (override.strip() or None) if assigning else None,
                              "note": note or None, "review_ack": ack})
            st.markdown("##### Audit trail")
            st.caption("ts is UTC. Human actions: wall-clock time of the click. Work-order rows: the work order's "
                       "own (data) time.")
            st.dataframe(pd.DataFrame(case["audit"])[["ts", "action", "actor", "from_status", "to_status", "details"]],
                         hide_index=True, width="stretch")
        st.link_button("Export full audit (CSV)", f"{os.getenv('PUBLIC_API_URL', API)}/audit/export.csv")

# ---------------- ingest ----------------
elif nav == "Ingest & scenarios":
    st.markdown("Replay a scenario bundle from `Data_Pack/scenarios/` (same as `python -m app.cli scenario X`).")
    # Stable layout: buttons first, then ONE always-present placeholder for the outcome. Messages never appear above
    # the buttons, so the element order is identical on every run (no faded duplicate row while the rerun redraws).
    def ingest_action(box, slot, spinner, method, path, done, **kw):
        """Run the action inside its placeholder (with a spinner); keep the outcome for the next run, then rerun."""
        with box, st.spinner(spinner):
            res, err = api(method, path, **kw)
        st.session_state[slot] = [("error", err)] if err else done(res)
        if not err:
            st.rerun()

    def show_outcome(box, slot):
        with box.container():
            for level, msg in st.session_state.get(slot, []):
                getattr(st, level)(msg)

    cols = st.columns(6)
    labels = {"A": "Billing spike", "B": "Report flood", "C": "Stale pressure", "D": "Heat + leak", "E": "WO closure"}
    clicked = None
    for c, (k, v) in zip(cols, labels.items()):
        if c.button(f"{k}: {v}"):
            clicked = k
    reset_clicked = cols[5].button("↺ Reset baseline")
    replay_box = st.empty()
    if clicked:
        ingest_action(replay_box, "replay_outcome", "Re-ranking all DMAs…", "POST", f"/scenario/{clicked}",
                      lambda res: [("success", f"Scenario {clicked}: " + json.dumps(
                          [(r['kind'], r['accepted'], r['rejected']) for r in res['results']])
                          + f" · rank changes {res['rank_changes']}")])
    elif reset_clicked:
        ingest_action(replay_box, "replay_outcome", "Re-ranking all DMAs…", "POST", "/admin/reset",
                      lambda r: [("success", "Baseline reloaded (samples + generated history)")])
    show_outcome(replay_box, "replay_outcome")
    st.divider()
    kind = st.selectbox("Upload CSV as", ["dma_metrics", "citizen_reports", "work_orders", "pressure_events"])
    up = st.file_uploader("CSV file (e.g. samples/invalid_ingest.csv)", type=["csv"])
    ingest_clicked = up is not None and st.button("Ingest file")
    holdout_clicked = st.button("Apply holdout_injection.csv (self-test)")
    upload_box = st.empty()
    if ingest_clicked:
        ingest_action(upload_box, "upload_outcome", "Ingesting and re-ranking…", "POST",
                      f"/ingest/{kind}?source={up.name}",
                      lambda res: [("success", f"accepted {res['accepted']} · rejected {res['rejected']}")]
                      + [("error", f"row {r['row_num']}: {'; '.join(r['errors'])}") for r in res.get("rejections", [])],
                      data=up.getvalue(), headers={"content-type": "text/csv"})
    elif holdout_clicked:
        ingest_action(upload_box, "upload_outcome", "Re-ranking all DMAs…", "POST", "/admin/holdout",
                      lambda r: [("success", f"holdout accepted {r['accepted']}")])
    show_outcome(upload_box, "upload_outcome")
    rej, _ = api("GET", "/rejections")
    st.markdown("##### Rejection log")
    if rej:
        st.dataframe(pd.DataFrame(rej), hide_index=True, width="stretch")
    rv, _ = api("GET", "/reports/review")
    st.markdown("##### Reports needing review / language corrected")
    if rv:
        st.dataframe(pd.DataFrame(rv)[["report_id", "text", "language", "detected_language", "dma_id_hint",
                                       "resolve_method", "needs_review"]], hide_index=True)

# ---------------- ops ----------------
elif nav == "Ops & resilience":
    st.markdown("#### Health")
    st.json(health or {"error": herr})
    db_failure = (health or {}).get("db") == "simulated_failure"
    if st.button("Restore DB" if db_failure else "Simulate DB failure", disabled=bool(herr)):
        enabled = "false" if db_failure else "true"
        message = "Database restored." if db_failure else "Simulated outage. The priority queue is read-only."
        act("POST", f"/admin/simulate/db_failure?enabled={enabled}", lambda _: [("info", message)])
    st.markdown("#### Resilience demo — switch an intelligence role off / on")
    rcols = st.columns(5)
    for c, r in zip(rcols, ["temporal", "hydraulic", "reports", "impact", "fusion"]):
        on = (health or {}).get("roles", {}).get(r) == "enabled"
        if c.button(f"{'Disable' if on else 'Enable'} {r}", disabled=db_failure):
            api("POST", f"/admin/roles/{r}?enabled={'false' if on else 'true'}")
            st.rerun()
    st.caption("Disabling a role → fusion uses remaining roles and surfaces the gap. Disabling fusion → fallback ranker "
               "+ manual review on every item.")
    st.markdown("#### Recent audit / system events")
    au, _ = api("GET", "/audit?limit=50")
    if au:
        st.dataframe(pd.DataFrame(au), hide_index=True, width="stretch")
    st.markdown(f"Prometheus metrics: `{API}/metrics` · JSON logs: `runtime/logs/app.jsonl`")
