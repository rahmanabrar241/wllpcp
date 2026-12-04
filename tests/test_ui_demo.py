"""UI walkthrough of docs/DEMO_SCRIPT.md, driven headlessly with Streamlit AppTest (no browser).

Starts its own API on port 8010 with a throwaway DB + log folder (never runtime/), stops it at the end.
Hard limit: HARD_LIMIT_S for the whole walkthrough.   Run:  python -m pytest -q tests/test_ui_demo.py
"""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
PORT = 8010
API = f"http://127.0.0.1:{PORT}"
HARD_LIMIT_S = 480
_t0 = time.monotonic()  # reset when the UI tests start (api fixture), not at import / collection time


def _port_in_use(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


@pytest.fixture(scope="module")
def api():
    global _t0
    _t0 = time.monotonic()  # the hard limit covers the UI tests only, not the test files that ran before
    if _port_in_use(PORT):
        pytest.fail(f"port {PORT} already in use - refusing to test against an unknown server")
    tmp = tempfile.mkdtemp(prefix="water_ui_")
    # minimal environment: only what Python/sockets need on Windows + our throwaway paths
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    env.update(DB_PATH=os.path.join(tmp, "ui.db"), LOG_DIR=os.path.join(tmp, "logs"))
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                             "--port", str(PORT)], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 90
        while True:
            try:
                if requests.get(f"{API}/health", timeout=2).ok:
                    break
            except requests.RequestException:
                pass
            if proc.poll() is not None or time.monotonic() > deadline:
                pytest.fail("test API did not start")
            time.sleep(0.5)
        yield API
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


# ---------- helpers ----------
def _check_time():
    assert time.monotonic() - _t0 < HARD_LIMIT_S, "UI walkthrough exceeded hard time limit"


def ok(at, step):
    _check_time()
    assert not at.exception, f"{step}: UI exception {[e.value for e in at.exception]}"
    return at


QUEUE, CASES, INGEST, OPS = "Priority queue", "Cases", "Ingest & scenarios", "Ops & resilience"


def nav(at):
    return at.segmented_control(key="nav")


def go(at, section):
    """Switch section with the navigation control (only the active section is drawn)."""
    return ok(nav(at).set_value(section).run(), f"go {section}")


def fresh(step, section=QUEUE):
    at = ok(AppTest.from_file(str(ROOT / "ui" / "app.py"), default_timeout=60).run(), step)
    return at if section == QUEUE else go(at, section)


def widget(items, label):
    for w in items:
        if w.label == label:
            return w
    raise AssertionError(f"widget {label!r} not found in {[w.label for w in items]}")


def click(at, label, step):
    return ok(widget(at.button, label).click().run(), step)


def texts(elems):
    return [e.value for e in elems]


def pick(at, label, contains):
    sb = widget(at.selectbox, label)
    opt = next(o for o in sb.options if contains in o)
    return sb.select(opt)


def queue_row(at, dma):
    df = at.dataframe[0].value
    return df[df["DMA"] == dma].iloc[0]


# ---------- walkthrough ----------
def test_demo_script_walkthrough(api, monkeypatch):
    monkeypatch.setenv("API_URL", API)  # ui/app.py reads this at script start

    # Baseline + Bangla
    at = fresh("baseline", INGEST)
    at = click(at, "↺ Reset baseline", "reset")
    assert any("Baseline reloaded" in s for s in texts(at.success)), texts(at.error)
    at = fresh("after reset")
    at = ok(widget(at.radio, "Alert language").set_value("বাংলা").run(), "bangla")

    # Scenario B
    at = click(fresh("pre-B", INGEST), "B: Report flood", "scenario B")
    assert any("Scenario B" in s for s in texts(at.success)), texts(at.error)
    at = fresh("after B")
    row = queue_row(at, "DMA-DHN-003")
    assert "Needs review" in row["Flags"]
    assert row["Next step"] == "Verify reports"
    at = ok(pick(at, "Inspect DMA", "DMA-DHN-003").run(), "inspect DHN-003")
    assert any("Verification-first" in m for m in texts(at.markdown))
    assert any("Signals disagree" in e for e in texts(at.error))
    assert any("PRIORITY CASE: DMA-DHN-003 | Rank #" in s for s in texts(at.subheader))  # detail card
    card = next(m for m in texts(at.markdown) if "**Impact:**" in m)
    assert "**Evidence:**" in card and "**Caveat" in card and "**Next safe step:**" in card
    for heading in ("Evidence (inspectable)", "Alternatives considered", "Humans still decide"):
        assert any(heading in m for m in texts(at.markdown)), heading

    # Map: centred on the DMAs, sensible zoom, legend caption
    view = json.loads(at.get("deck_gl_json_chart")[0].proto.json)["initialViewState"]
    assert 23.70 <= view["latitude"] <= 23.88 and 90.35 <= view["longitude"] <= 90.45 and view["zoom"] == 11
    assert any("red = priority 40+" in c for c in texts(at.caption))

    # Reset -> Scenario C
    at = click(fresh("pre-reset C", INGEST), "↺ Reset baseline", "reset before C")
    at = click(fresh("pre-C", INGEST), "C: Stale pressure", "scenario C")
    at = fresh("after C")
    assert any("DEGRADED" in w for w in texts(at.warning))
    assert "Degraded" in queue_row(at, "DMA-GUL-014")["Flags"]
    assert queue_row(at, "DMA-GUL-014")["Next step"].startswith("Provisional")
    assert "Degraded" not in queue_row(at, "DMA-DHN-003")["Flags"]
    full = at.dataframe[1].value  # full details table (expander) keeps every column
    assert {"Pattern", "Next step (full)", "Crew suggestion", "Case"} <= set(full.columns)
    assert any("stale" in c for c in texts(at.sidebar.caption))

    # Case flow on GUL-014 (review_required under C)
    cid = next(c["case_id"] for c in requests.get(f"{API}/cases", timeout=10).json()
               if c["dma_id"] == "DMA-GUL-014" and c["status"] not in ("resolved", "closed"))

    def apply(to, ack, step, owner="crew_lead_night", crew="CREW-N1"):
        a = fresh(step, CASES)
        pick(a, "Case", cid)
        a = ok(a.run(), step + " select case")
        pick(a, "Move to", to)
        widget(a.text_input, "Owner (role or person)").input(owner)
        if crew:
            pick(a, "Crew (optional)", crew)
        cb = widget(a.checkbox, "I reviewed the evidence and caveats (human review)")
        cb.check() if ack else cb.uncheck()
        return ok(widget(a.button, "Apply").click().run(), step)

    before = requests.get(f"{API}/cases/{cid}", timeout=10).json()
    at = apply("assigned", False, "assign without review ack")
    assert any("409" in e and "review_required" in e for e in texts(at.error)), texts(at.error)
    after = requests.get(f"{API}/cases/{cid}", timeout=10).json()
    assert len(after["audit"]) == len(before["audit"]) and after["status"] == before["status"]
    at = apply("assigned", True, "assign with review ack")
    assert any("-> assigned" in s for s in texts(at.success)), texts(at.error)
    at = apply("acknowledged", False, "acknowledge", crew=None)
    at = apply("in_progress", False, "in_progress", crew=None)
    case = requests.get(f"{API}/cases/{cid}", timeout=10).json()
    assert case["status"] == "in_progress" and case["owner"] == "crew_lead_night"
    assert case["assigned_crew"] == "CREW-N1"
    assert {"assigned", "acknowledged", "in_progress"} <= {a["to_status"] for a in case["audit"]}

    # Resilience: reports off/on, fusion off/on
    at = click(fresh("pre reports off", OPS), "Disable reports", "disable reports")
    at = fresh("reports off")
    assert any("Role gap" in w for w in texts(at.warning))
    assert at.dataframe[0].value["Flags"].str.contains("Needs review").all()
    at = click(go(at, OPS), "Enable reports", "enable reports")
    at = click(fresh("pre fusion off", OPS), "Disable fusion", "disable fusion")
    at = fresh("fusion off")
    assert any("FALLBACK RANKER ACTIVE" in e for e in texts(at.error))
    at = click(go(at, OPS), "Enable fusion", "enable fusion")
    assert not any("FALLBACK RANKER ACTIVE" in e for e in texts(fresh("fusion on").error))

    # Invalid ingest upload
    at = fresh("pre upload", INGEST)
    pick(at, "Upload CSV as", "dma_metrics")
    csv = (ROOT / "Data_Pack" / "samples" / "invalid_ingest.csv").read_bytes()
    at.file_uploader[0].upload("invalid_ingest.csv", csv, "text/csv")
    at = ok(at.run(), "upload")
    at = click(at, "Ingest file", "ingest invalid file")
    assert any("accepted 0 · rejected 6" in s for s in texts(at.success)), texts(at.error)
    assert sum(e.startswith("row ") for e in texts(at.error)) == 6


def test_action_keeps_current_section(api, monkeypatch):
    """Bug: with st.tabs, clicking scenario A on the Ingest tab jumped to the Priority queue tab on st.rerun().
    The selected section must survive the rerun, and only the active section is drawn."""
    monkeypatch.setenv("API_URL", API)
    at = fresh("start")
    assert nav(at).options == [QUEUE, CASES, INGEST, OPS] and nav(at).value == QUEUE
    at = click(go(at, INGEST), "A: Billing spike", "scenario A")
    assert any("Scenario A" in s for s in texts(at.success)), texts(at.error)
    assert nav(at).value == INGEST, "section changed after the action's rerun"
    order = [(n.type, getattr(n, "label", None) or getattr(n, "value", None)) for n in at.main]
    btn = order.index(("button", "A: Billing spike"))
    msg = next(i for i, (t, v) in enumerate(order) if t == "success" and "Scenario A" in str(v))
    assert btn < msg, "outcome message must render below the scenario buttons (stable layout)"
    assert "Upload CSV as" in [s.label for s in at.selectbox]  # ingest section drawn ...
    assert "Inspect DMA" not in [s.label for s in at.selectbox]  # ... priority queue section not drawn
    at = ok(nav(at).set_value(None).run(), "click the selected section again")  # deselect -> stay put
    assert nav(at).value == INGEST and "Upload CSV as" in [s.label for s in at.selectbox]
    at = click(go(at, OPS), "Disable temporal", "disable a role (st.rerun outside act)")
    assert nav(at).value == OPS
    at = click(at, "Enable temporal", "re-enable role")
    assert nav(at).value == OPS


def test_demo_users_per_role_and_actor_in_audit(api, monkeypatch):
    """One sidebar selectbox of fixed synthetic users sets both role and actor; the audit records 'user (role)'."""
    monkeypatch.setenv("API_URL", API)
    at = fresh("start")
    signed_in = widget(at.sidebar.selectbox, "Signed in as (demo user)")
    assert signed_in.options == ["Rahim · Control room coordinator", "Sadia · Control room coordinator",
                                 "Karim · Crew / leak detection lead", "Nadia · NRW analyst"]
    assert [s.label for s in at.sidebar.selectbox] == ["Signed in as (demo user)"], "separate role/user controls remain"
    assert not at.sidebar.text_input, "free-text name input still present"
    assert any("Synthetic demo users; no login" in c for c in texts(at.sidebar.caption))
    at = ok(signed_in.select("Sadia · Control room coordinator").run(), "pick sadia")
    dma = at.dataframe[0].value["DMA"].iloc[0]
    at = ok(pick(at, "Inspect DMA", dma).run(), "inspect top DMA")
    at = click(at, f"Open new case for {dma}", "open case")
    cid = next(s for s in texts(at.success) if s.startswith("Created ")).split()[1]
    audit = requests.get(f"{API}/cases/{cid}", timeout=10).json()["audit"]
    assert any(a["actor"] == "coordinator.sadia (coordinator)" for a in audit), [a["actor"] for a in audit]

    for choice, crew_lead in (("Karim · Crew / leak detection lead", True), ("Nadia · NRW analyst", False),
                              ("Rahim · Control room coordinator", False)):
        at = ok(widget(at.sidebar.selectbox, "Signed in as (demo user)").select(choice).run(), choice)
        assert widget(at.button, f"Open new case for {dma}").disabled == crew_lead, choice


def test_crew_override_and_snapshot_guard_in_ui(api, monkeypatch):
    """crew-fix rules through the UI: a broken crew rule gives a clear 409 + hint, an Override reason makes it go
    through (audited); the crew is sent only on 'assigned'; a read-only snapshot disables new cases + assignment."""
    monkeypatch.setenv("API_URL", API)
    click(fresh("start", INGEST), "↺ Reset baseline", "reset")
    post = lambda path, **body: requests.post(f"{API}{path}", json=body, timeout=30)  # noqa: E731
    new_case = lambda dma: post("/cases", dma_id=dma, actor="tester").json()["case_id"]  # noqa: E731

    # Find a case whose CREW-N1 assignment breaks an overridable rule (wrong type or capacity) - set up via API.
    blocked = None
    for item in requests.get(f"{API}/queue", timeout=30).json()["items"]:
        cid = new_case(item["dma_id"])
        r = post(f"/cases/{cid}/transition", to_status="assigned", actor="tester", owner="crew_lead_night",
                 crew_id="CREW-N1", review_ack=True)
        if r.status_code == 409 and "override_reason" in r.json()["detail"]:
            blocked = cid
            break
    assert blocked, "setup: no overridable crew violation found"

    def assign_in_ui(cid, override, step):
        a = fresh(step, CASES)
        pick(a, "Case", cid)
        a = ok(a.run(), step + " select case")
        pick(a, "Move to", "assigned")
        widget(a.text_input, "Owner (role or person)").input("crew_lead_night")
        pick(a, "Crew (optional)", "CREW-N1")
        widget(a.text_input, "Override reason (only if a crew rule is broken)").input(override)
        widget(a.checkbox, "I reviewed the evidence and caveats (human review)").check()
        return ok(widget(a.button, "Apply").click().run(), step)

    at = assign_in_ui(blocked, "", "assign without override")
    assert any(e.startswith("Not applied (409 conflict)") and "override_reason" in e for e in texts(at.error)), \
        texts(at.error)
    assert any("Override reason" in i for i in texts(at.info))
    at = assign_in_ui(blocked, "Only crew on shift; supervisor approved", "assign with override")
    assert any("-> assigned" in s for s in texts(at.success)), texts(at.error)
    last = requests.get(f"{API}/cases/{blocked}", timeout=10).json()["audit"][-1]
    assert "Only crew on shift" in last["details"] and "crew_violations" in last["details"]

    # A crew picked while moving to a non-assign status is not sent (the API would reject it).
    pick(at, "Move to", "acknowledged")
    pick(at, "Crew (optional)", "CREW-N1")
    at = ok(widget(at.button, "Apply").click().run(), "acknowledge with a crew selected")
    assert any("-> acknowledged" in s for s in texts(at.success)), texts(at.error)

    # Read-only snapshot: no new case, no 'assigned' option, with explanations.
    fresh_case = new_case("DMA-GUL-014")
    assert post("/admin/simulate/db_failure?enabled=true").ok
    try:
        at = fresh("snapshot queue")
        dma = at.dataframe[0].value["DMA"].iloc[0]
        at = ok(pick(at, "Inspect DMA", dma).run(), "snapshot inspect")
        assert widget(at.button, f"Open new case for {dma}").disabled
        assert any("read-only snapshot" in c for c in texts(at.caption))
        at = go(at, CASES)
        pick(at, "Case", fresh_case)
        at = ok(at.run(), "snapshot select case")
        assert "assigned" not in widget(at.selectbox, "Move to").options
        assert any("'assigned' is not offered" in c for c in texts(at.caption))
    finally:
        assert post("/admin/simulate/db_failure?enabled=false").ok
    at = fresh("live again")
    dma = at.dataframe[0].value["DMA"].iloc[0]
    at = ok(pick(at, "Inspect DMA", dma).run(), "live inspect")
    assert not widget(at.button, f"Open new case for {dma}").disabled


ALLOWED_SYMBOLS = set("🟢🟡🔴🟠⚪↺→—·±")  # status dots + plain typographic symbols


def emoji_found(source):
    """Emoji/pictographs used anywhere in ui/app.py, other than the allowed status dots and symbols."""
    found = re.findall(r"[←-⯿\U0001F000-\U0001FAFF️]", source)
    return sorted({c for c in found if c not in ALLOWED_SYMBOLS and c != "️"})


def test_no_emojis_except_status_dots():
    assert emoji_found((ROOT / "ui" / "app.py").read_text(encoding="utf-8")) == []


def test_header_shows_data_clock_utc_and_bst(api, monkeypatch):
    monkeypatch.setenv("API_URL", API)
    at = fresh("header")
    t = datetime.fromisoformat(requests.get(f"{API}/health", timeout=10).json()["as_of"].replace("Z", "+00:00"))
    want = f"{t:%Y-%m-%d %H:%M} UTC · {t + timedelta(hours=6):%Y-%m-%d %H:%M} BST (UTC+6)"
    assert any(want in m for m in texts(at.markdown) + texts(at.caption)), f"header missing {want!r}"
    assert any("wall-clock" in c for c in texts(at.caption)), "audit wall-clock note missing"
    # KPI cards
    kpis = {m.label: m.value for m in at.metric}
    for label in ("DMAs needing review", "Degraded DMAs", "Open cases", "Ingest status", "Data clock"):
        assert label in kpis, f"KPI card {label!r} missing: {list(kpis)}"
    items = requests.get(f"{API}/queue", timeout=30).json()["items"]
    assert kpis["DMAs needing review"] == f"{sum(i['review_required'] for i in items)} / {len(items)}"
    assert kpis["Data clock"] == f"{t:%d %b %H:%M} UTC"


def test_review_rows_tinted_and_contribution_chart(api, monkeypatch):
    monkeypatch.setenv("API_URL", API)
    at = click(fresh("start", INGEST), "↺ Reset baseline", "reset")
    at = go(click(at, "B: Report flood", "scenario B"), QUEUE)
    df = at.dataframe[0]
    review_rows = {i for i, v in enumerate(df.value["Flags"]) if "Needs review" in v}
    css_blocks = df.proto.arrow_data.styler.styles.split("}")
    tinted = {int(n) for b in css_blocks if "250, 178, 25" in b for n in re.findall(r"_row(\d+)_", b)}
    assert review_rows and tinted == review_rows, (review_rows, tinted)

    at = ok(pick(at, "Inspect DMA", "DMA-DHN-003").run(), "inspect DHN-003")
    specs = [json.loads(n.proto.spec) for n in at.get("vega_lite_chart")]
    bar = next(s for s in specs if "Priority points by role" in json.dumps(s.get("title", "")))
    assert "DMA-DHN-003" in json.dumps(bar["title"]) and bar["mark"]["color"] == "#2a78d6"
    # caption claim: bars add up to the priority (no R8 here)
    item = next(i for i in requests.get(f"{API}/queue?full=true", timeout=30).json()["items"]
                if i["dma_id"] == "DMA-DHN-003")
    pts = sum(v["contribution"] for k, v in item["factors"].items() if k != "impact")
    assert "R8_recently_repaired" not in item["policy_trace"] and abs(pts - item["priority"]) <= 0.2


def test_ui_shows_fresh_data_right_after_actions(api, monkeypatch):
    """One continuous session, like a real operator: after a scenario click / case transition the UI must show
    the new state, not the pre-click data."""
    monkeypatch.setenv("API_URL", API)
    at = click(fresh("start", INGEST), "↺ Reset baseline", "reset")
    at = go(click(at, "B: Report flood", "scenario B (same session)"), QUEUE)
    api_q = {i["dma_id"]: i for i in requests.get(f"{API}/queue", timeout=30).json()["items"]}
    assert queue_row(at, "DMA-DHN-003")["Priority"] == api_q["DMA-DHN-003"]["priority"], \
        "queue tab still shows pre-scenario data after clicking B"

    cid = next(c["case_id"] for c in requests.get(f"{API}/cases", timeout=10).json()
               if c["dma_id"] == "DMA-GUL-014" and c["status"] not in ("resolved", "closed"))
    at = go(at, CASES)
    pick(at, "Case", cid)
    at = ok(at.run(), "select case")
    pick(at, "Move to", "assigned")
    widget(at.text_input, "Owner (role or person)").input("crew_lead_night")
    widget(at.checkbox, "I reviewed the evidence and caveats (human review)").check()
    at = ok(widget(at.button, "Apply").click().run(), "assign (same session)")
    assert any("status **assigned**" in m for m in texts(at.markdown)), "case status line not refreshed"
    assert "acknowledged" in widget(at.selectbox, "Move to").options, "next transitions not refreshed"
    assert any("-> assigned" in s for s in texts(at.success)), "confirmation message lost"
