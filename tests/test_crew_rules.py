import asyncio
import json

import pytest
from httpx import ASGITransport, AsyncClient

from app import cases, db, ingest, service
from app.main import app


@pytest.fixture
def new_case():
    ingest.load_baseline()
    service.bump()
    return cases.create_case("DMA-GUL-014", "tester")["case_id"]


def assign(case_id, crew_id, **kwargs):
    return cases.transition(case_id, "assigned", "tester", owner="crew lead", crew_id=crew_id,
                            review_ack=True, **kwargs)


def test_unknown_crew_rejected_on_assignment(new_case):
    with pytest.raises(cases.CaseError, match="unknown crew"):
        assign(new_case, "CREW-UNKNOWN")


def test_unavailable_crew_rejected_on_assignment(new_case):
    with pytest.raises(cases.CaseError, match="crew CREW-N2 is busy"):
        assign(new_case, "CREW-N2")


def test_crew_cannot_change_on_acknowledgement(new_case):
    assign(new_case, "CREW-N1")
    with pytest.raises(cases.CaseError, match="crew can only change on assignment"):
        cases.transition(new_case, "acknowledged", "tester", crew_id="CREW-D2")
    assert cases.get_case(new_case)["assigned_crew"] == "CREW-N1"


def transition_details(case):
    return json.loads(next(row["details"] for row in reversed(case["audit"]) if row["action"] == "transition"))


def assert_override(case, reason, violation):
    assert case["assigned_crew"] == "CREW-N1"
    details = transition_details(case)
    assert details["override_reason"] == reason
    assert any(message.startswith(violation) for message in details["crew_violations"])


def test_off_shift_requires_and_audits_api_override(new_case):
    ingest.replay_scenario("D")
    service.bump()

    async def check():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            url = f"/cases/{new_case}/transition"
            body = {"to_status": "assigned", "actor": "tester", "owner": "crew lead",
                    "crew_id": "CREW-N1", "review_ack": True}
            denied = await client.post(url, json={**body, "override_reason": "  "})
            assert denied.status_code == 409
            assert "off shift" in denied.json()["detail"]
            too_long = await client.post(url, json={**body, "override_reason": "x" * 301})
            assert too_long.status_code == 422
            reason = "Operations approved shift extension"
            allowed = await client.post(url, json={**body, "override_reason": reason})
            assert allowed.status_code == 200
            assert_override(allowed.json(), reason, "off shift")

    asyncio.run(check())


def test_wrong_crew_type_requires_and_audits_override(new_case):
    db.ex("UPDATE crews SET crew_type=? WHERE crew_id=?", ("pressure_survey", "CREW-N1"))
    with pytest.raises(cases.CaseError, match="wrong crew type"):
        assign(new_case, "CREW-N1")
    reason = "Crew lead confirmed acoustic equipment is available"
    assert_override(assign(new_case, "CREW-N1", override_reason=reason), reason, "wrong crew type")


def test_third_active_assignment_requires_and_audits_capacity_override(new_case):
    second = cases.create_case("DMA-GUL-014", "tester")["case_id"]
    third = cases.create_case("DMA-GUL-014", "tester")["case_id"]
    assign(new_case, "CREW-N1")
    assign(second, "CREW-N1")
    # Reassigning an existing case to the same crew does not consume a third slot.
    assert assign(second, "CREW-N1")["assigned_crew"] == "CREW-N1"
    with pytest.raises(cases.CaseError, match="crew capacity reached"):
        assign(third, "CREW-N1")
    reason = "Supervisor approved a third active job"
    assert_override(assign(third, "CREW-N1", override_reason=reason), reason, "crew capacity reached")


def test_scenario_c_demo_assignment_succeeds_without_override(new_case):
    ingest.replay_scenario("C")
    service.bump()
    assigned = assign(new_case, "CREW-N1")
    assert assigned["status"] == "assigned"
    assert assigned["assigned_crew"] == "CREW-N1"
    assert "override_reason" not in transition_details(assigned)


def test_override_cannot_bypass_unavailable_crew(new_case):
    with pytest.raises(cases.CaseError, match="crew CREW-N2 is busy"):
        assign(new_case, "CREW-N2", override_reason="Operator requested urgent reassignment")
