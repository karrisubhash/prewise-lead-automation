"""The lead status flow. Every status change goes through set_status, so code (not a prompt) enforces it."""
from . import db

TRANSITIONS = {
    "new": {"scored", "opted_out"},
    "scored": {"qualifying", "booking_offered", "follow_up_sent", "parked", "handed_over", "closed", "opted_out"},
    "qualifying": {"scored", "handed_over", "closed", "opted_out"},
    "booking_offered": {"scored", "handed_over", "closed", "opted_out"},
    "follow_up_sent": {"scored", "handed_over", "closed", "opted_out"},
    "parked": {"scored", "handed_over", "closed", "opted_out"},
    "handed_over": {"closed", "opted_out"},
    "closed": {"opted_out"},
    "opted_out": set(),
}


class InvalidTransition(Exception):
    pass


def set_status(con, lead_id: int, new: str, note: str = "", **fields):
    old = db.row(con, lead_id)["status"]
    if new != old and new not in TRANSITIONS[old]:
        raise InvalidTransition(f"{old} -> {new}")
    db.update(con, lead_id, status=new, **fields)
    if new != old:
        db.event(con, lead_id, "status", f"{old} -> {new}" + (f" ({note})" if note else ""))
