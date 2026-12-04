import pytest

from app import cases, ingest, service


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
