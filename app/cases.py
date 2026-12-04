"""Human-owned case workflow with a full audit trail.
new -> assigned -> acknowledged -> in_progress -> resolved -> closed
any open state -> escalated -> assigned | resolved
Nothing is dispatched automatically: every assignment needs a named human actor."""
from threading import Lock

from . import db
from .logs import log_event
from .observability import CASE_TRANS

TRANSITIONS = {
    "new": {"assigned", "escalated", "closed"},
    "assigned": {"acknowledged", "escalated", "assigned"},
    "acknowledged": {"in_progress", "escalated"},
    "in_progress": {"resolved", "escalated"},
    "escalated": {"assigned", "resolved"},
    "resolved": {"closed", "in_progress"},
    "closed": set(),
}
WO_TO_CASE = {"open": "new", "assigned": "assigned", "in_progress": "in_progress", "closed": "resolved",
              "escalated": "escalated"}
_transition_lock = Lock()


class CaseError(ValueError):
    pass


def _live_queue():
    from .service import get_queue

    queue = get_queue()
    if queue.get("stale_snapshot"):
        raise CaseError(f"Read-only snapshot (computed {queue['computed_at']}): live ranking unavailable; "
                        "new cases and assignments are blocked")
    return queue


def seed_cases_from_work_orders():
    for w in db.q("SELECT * FROM work_orders"):
        cid = f"CASE-{w['wo_id']}"
        status = WO_TO_CASE.get(w["status"], "new")
        db.upsert("cases", {"case_id": cid, "dma_id": w["dma_id"], "wo_id": w["wo_id"],
                            "title": f"{w['type']} ({w['wo_id']})", "status": status,
                            "owner": w["assignee_role"], "assigned_crew": None, "next_step": None,
                            "priority_at_open": None, "confidence_at_open": None,
                            "created_at": w["opened_at"], "updated_at": w["opened_at"]})
        db.audit("case", cid, "created_from_work_order", "ingest:samples", None, status,
                 {"wo_id": w["wo_id"], "owner": w["assignee_role"]}, ts=w["opened_at"])


def create_case(dma_id, actor, queue_item=None, title=None):
    if not actor:
        raise CaseError("actor is required")
    _live_queue()
    n = db.q("SELECT COUNT(*) n FROM cases")[0]["n"] + 1
    cid = f"CASE-{n:04d}"
    wo = db.q("SELECT wo_id FROM work_orders WHERE dma_id=? AND status!='closed' ORDER BY opened_at", (dma_id,))
    qi = queue_item or {}
    db.upsert("cases", {"case_id": cid, "dma_id": dma_id, "wo_id": wo[0]["wo_id"] if wo else None,
                        "title": title or qi.get("headline") or "Operator case", "status": "new", "owner": None,
                        "assigned_crew": None, "next_step": qi.get("next_step"),
                        "priority_at_open": qi.get("priority"), "confidence_at_open": qi.get("confidence"),
                        "created_at": db.now_iso(), "updated_at": db.now_iso()})
    db.audit("case", cid, "created", actor, None, "new",
             {"dma_id": dma_id, "rank": qi.get("rank"), "priority": qi.get("priority"),
              "confidence": qi.get("confidence"), "review_required": qi.get("review_required"),
              "policy_version": qi.get("policy_version")})
    log_event("case_created", case_id=cid, dma_id=dma_id, actor=actor)
    _bump()
    return get_case(cid)


def transition(case_id, to_status, actor, owner=None, crew_id=None, note=None, review_ack=False,
               override_reason=None):
    if override_reason is not None and len(override_reason) > 300:
        raise CaseError("override_reason must be at most 300 characters")
    # Serialize the capacity check and assignment for simultaneous API requests.
    with _transition_lock:
        return _transition(case_id, to_status, actor, owner, crew_id, note, review_ack,
                           (override_reason or "").strip())


def _transition(case_id, to_status, actor, owner, crew_id, note, review_ack, override_reason):
    c = db.q("SELECT * FROM cases WHERE case_id=?", (case_id,))
    if not c:
        raise CaseError("case not found")
    c = c[0]
    if not actor:
        raise CaseError("actor is required (human ownership)")
    if crew_id is not None and to_status != "assigned":
        raise CaseError("crew can only change on assignment")
    if to_status not in TRANSITIONS.get(c["status"], set()):
        raise CaseError(f"transition {c['status']} -> {to_status} not allowed")
    violations = []
    if to_status == "assigned":
        queue = _live_queue()
        if not owner:
            raise CaseError("owner is required to assign")
        selected_crew = None
        if crew_id is not None:
            crew = db.q("SELECT * FROM crews WHERE crew_id=?", (crew_id,))
            if not crew:
                raise CaseError("unknown crew")
            if crew[0]["status"] != "available":
                raise CaseError(f"crew {crew_id} is {crew[0]['status']}")
            selected_crew = crew[0]
        item = next((i for i in queue["items"] if i["dma_id"] == c["dma_id"]), None)
        if item and item.get("review_required") and not review_ack:
            raise CaseError("review_required: operator must confirm human review before assigning")
        if selected_crew is not None:
            from .ingest import as_of
            from .intel.impact import STEP_CREW, crew_violations

            needed_type = STEP_CREW.get(item.get("next_step_code")) if item else None
            active_load = db.q(
                "SELECT COUNT(*) AS n FROM cases WHERE assigned_crew=? AND case_id<>? "
                "AND status IN ('assigned','acknowledged','in_progress')", (crew_id, case_id)
            )[0]["n"]
            violations = crew_violations(selected_crew, needed_type, as_of(), active_load)
            if violations and not override_reason:
                raise CaseError("crew assignment requires override_reason: " + "; ".join(violations))
    upd = {"status": to_status, "updated_at": db.now_iso()}
    if owner:
        upd["owner"] = owner
    if crew_id is not None:
        upd["assigned_crew"] = crew_id
    sets = ", ".join(f"{k}=?" for k in upd)
    db.ex(f"UPDATE cases SET {sets} WHERE case_id=?", (*upd.values(), case_id))
    details = {"owner": owner or c["owner"], "crew_id": crew_id, "note": note, "review_ack": review_ack}
    if violations:
        details.update(crew_violations=violations, override_reason=override_reason)
    db.audit("case", case_id, "transition", actor, c["status"], to_status, details)
    CASE_TRANS.labels(to_status=to_status).inc()
    log_event("case_transition", case_id=case_id, from_status=c["status"], to_status=to_status, actor=actor)
    _bump()
    return get_case(case_id)


def sync_case_from_wo(wo, source):
    """Scenario E: a work-order closure resolves the linked case (owner preserved, audited)."""
    for c in db.q("SELECT * FROM cases WHERE wo_id=? AND status NOT IN ('resolved','closed')", (wo["wo_id"],)):
        new = WO_TO_CASE.get(wo["status"], c["status"])
        if new == c["status"]:
            continue
        db.ex("UPDATE cases SET status=?, updated_at=? WHERE case_id=?", (new, db.now_iso(), c["case_id"]))
        db.audit("case", c["case_id"], "synced_from_work_order", f"system:wo_sync({source})", c["status"], new,
                 {"wo_id": wo["wo_id"], "resolution_code": wo.get("resolution_code"), "notes": wo.get("notes"),
                  "closed_at": wo.get("closed_at"), "owner_preserved": c["owner"]}, ts=wo.get("closed_at"))
        log_event("case_synced", case_id=c["case_id"], to_status=new)
    _bump()


def get_case(case_id):
    c = db.q("SELECT * FROM cases WHERE case_id=?", (case_id,))
    if not c:
        return None
    c = c[0]
    c["audit"] = db.q("SELECT * FROM audit_log WHERE entity_id IN (?, ?) ORDER BY ts, id",
                      (case_id, c["wo_id"] or "-"))
    c["allowed_transitions"] = sorted(TRANSITIONS.get(c["status"], set()))
    return c


def list_cases():
    return db.q("SELECT * FROM cases ORDER BY CASE status WHEN 'closed' THEN 2 WHEN 'resolved' THEN 1 ELSE 0 END, "
                "updated_at DESC")


def _bump():
    from .service import bump
    bump()
