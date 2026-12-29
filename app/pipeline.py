"""The workflow: capture -> dedupe -> qualify -> score -> store -> follow up or hand over."""
import json
import re
import secrets
from datetime import timedelta

from pydantic import BaseModel, Field, field_validator, model_validator

from . import config, db, messaging, qualify

MAX_SEND_FAILURES = 3


class LeadIn(BaseModel):
    name: str = Field("", max_length=120)
    email: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=30)
    company: str | None = Field(None, max_length=120)
    message: str = Field("", max_length=4000)
    consent: bool = False
    external_id: str | None = Field(None, max_length=120)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v):
        v = (v or "").strip().lower()
        if not v:
            return None
        if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[a-z]{2,}", v):
            raise ValueError("invalid email")
        return v

    @field_validator("phone")
    @classmethod
    def clean_phone(cls, v):
        digits = re.sub(r"\D", "", v or "")
        if not digits:
            return None
        if len(digits) < 10:
            raise ValueError("phone needs at least 10 digits")
        return digits[-10:]

    @model_validator(mode="after")
    def reachable(self):
        if not self.email and not self.phone:
            raise ValueError("an email or a phone number is required")
        return self


def _find(con, lead: LeadIn):
    if lead.email:
        r = con.execute("SELECT * FROM leads WHERE email=?", (lead.email,)).fetchone()
        if r:
            return dict(r)
    if lead.phone:
        # Same phone but a different email is treated as a different person.
        for r in con.execute("SELECT * FROM leads WHERE phone=?", (lead.phone,)):
            if not (lead.email and r["email"]):
                return dict(r)
    return None


def ingest(lead: LeadIn, source: str) -> dict:
    """Single entry point for every source. Safe to call twice with the same delivery."""
    key = f"{source}:{lead.external_id}" if lead.external_id else None
    if key:
        with db.connect() as con:
            seen = con.execute("SELECT lead_id FROM seen_external WHERE key=?", (key,)).fetchone()
            if seen:
                return db.row(con, seen["lead_id"])

    # Model calls happen outside the database lock.
    facts = qualify.extract(lead.message)

    with db.connect() as con:
        if key:
            seen = con.execute("SELECT lead_id FROM seen_external WHERE key=?", (key,)).fetchone()
            if seen:
                return db.row(con, seen["lead_id"])
        old = _find(con, lead)
        if old:
            lead_id = old["id"]
            sources = sorted(set(old["sources"].split(",")) | {source})
            message = "\n---\n".join(x for x in (old["message"], lead.message) if x)[-8000:]
            db.update(con, lead_id, sources=",".join(sources), message=message,
                      name=old["name"] or lead.name, email=old["email"] or lead.email,
                      phone=old["phone"] or lead.phone, company=old["company"] or lead.company,
                      consent=int(old["consent"] or lead.consent))
            db.event(con, lead_id, "merged_duplicate", source)
        else:
            t = db.stamp()
            lead_id = con.execute(
                "INSERT INTO leads(name,email,phone,company,sources,message,consent,unsubscribe_token,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (lead.name, lead.email, lead.phone, lead.company, source, lead.message,
                 int(lead.consent), secrets.token_urlsafe(24), t, t)).lastrowid
            db.event(con, lead_id, "captured", source)
        if key:
            con.execute("INSERT INTO seen_external(key, lead_id) VALUES(?,?)", (key, lead_id))

        current = db.row(con, lead_id)
        total, band, reasons = qualify.score(facts, current["email"], current["phone"], current["company"])
        # A weaker or spam repeat must not downgrade what we already know about a real lead.
        if old and old["band"] not in (None, "spam") and (facts.spam or old["score"] > total):
            total, band, reasons = old["score"], old["band"], json.loads(old["reasons"])
        db.update(con, lead_id, facts=facts.model_dump_json(), score=total, band=band,
                  reasons=json.dumps(reasons))
        db.event(con, lead_id, "scored", {"score": total, "band": band, "method": facts.method})
        alert = _route(con, db.row(con, lead_id), facts, is_repeat=bool(old))

    if alert:
        messaging.alert_team(*alert)
    send_due(only=lead_id)
    with db.connect() as con:
        return db.row(con, lead_id)


def _handover(con, lead: dict, reason: str):
    db.update(con, lead["id"], status="handed_over", handover_reason=reason, next_followup_at=None)
    db.event(con, lead["id"], "handover", reason)
    return (db.row(con, lead["id"]), reason)


def _route(con, lead: dict, facts: qualify.Facts, is_repeat: bool):
    """Decide the next action. Returns an alert to send, if any."""
    status = lead["status"]
    if status in ("handed_over", "opted_out", "closed"):
        # A person already owns it, or they asked us to stop. Never restart automation.
        return (lead, "new message on an existing lead") if status == "handed_over" else None
    if facts.spam:
        if not is_repeat:
            db.update(con, lead["id"], status="discarded", next_followup_at=None)
            db.event(con, lead["id"], "discarded", "spam")
        return None
    reason = None
    if facts.complaint:
        reason = "complaint"
    elif facts.wants_human:
        reason = "asked for a person"
    elif facts.confidence < 0.5:
        reason = "low model confidence"
    elif facts.intent == "support":
        reason = "support request"
    elif lead["band"] == "hot":
        reason = "hot lead"
    elif not (lead["email"] and lead["consent"]):
        reason = "no email consent, contact manually"
    if reason:
        return _handover(con, lead, reason)
    if status in ("new", "discarded"):
        db.update(con, lead["id"], status="nurturing", next_followup_at=db.stamp())
        db.event(con, lead["id"], "follow_up_scheduled", "automatic")
    return None


def send_due(only: int | None = None) -> int:
    """Send every follow-up that is due. Each lead is claimed first so two workers cannot double-send."""
    delays = config.followup_delays()
    with db.connect() as con:
        sql = "SELECT * FROM leads WHERE status='nurturing' AND next_followup_at<=?"
        args = [db.stamp()]
        if only:
            sql += " AND id=?"
            args.append(only)
        due = [dict(r) for r in con.execute(sql, args)]
        for lead in due:
            db.update(con, lead["id"], next_followup_at=db.stamp(db.now() + timedelta(minutes=10)))

    sent = 0
    for lead in due:
        step = lead["followups_sent"]
        if step >= len(delays):
            with db.connect() as con:
                if db.row(con, lead["id"])["status"] == "nurturing":
                    db.update(con, lead["id"], status="closed", next_followup_at=None)
                    db.event(con, lead["id"], "closed", "no reply after all follow-ups")
            continue
        body, method = messaging.draft(lead, step)
        with db.connect() as con:
            # They may have replied or unsubscribed while the draft was being written.
            if db.row(con, lead["id"])["status"] != "nurturing":
                continue
        try:
            delivery = messaging.send_email(lead["email"], "About your enquiry", body)
        except Exception as exc:
            alert = None
            with db.connect() as con:
                failures = lead["send_failures"] + 1
                db.update(con, lead["id"], send_failures=failures,
                          next_followup_at=db.stamp(db.now() + timedelta(minutes=5 * 2 ** failures)))
                db.event(con, lead["id"], "send_failed", type(exc).__name__)
                if failures >= MAX_SEND_FAILURES:
                    alert = _handover(con, db.row(con, lead["id"]), "email delivery keeps failing")
            if alert:
                messaging.alert_team(*alert)
            continue
        with db.connect() as con:
            gap = delays[step + 1] if step + 1 < len(delays) else delays[-1]
            db.event(con, lead["id"], "follow_up_" + delivery, {"step": step + 1, "draft": method, "body": body})
            fields = {"followups_sent": step + 1, "send_failures": 0}
            if db.row(con, lead["id"])["status"] == "nurturing":
                fields["next_followup_at"] = db.stamp(db.now() + timedelta(minutes=gap))
            db.update(con, lead["id"], **fields)
        sent += 1
    return sent


def record_reply(lead_id: int, text: str) -> dict | None:
    with db.connect() as con:
        lead = db.row(con, lead_id)
        if not lead:
            return None
        db.event(con, lead_id, "reply", text[:2000])
        if re.fullmatch(r"\s*(stop|unsubscribe|remove me)\W*", text, re.I):
            db.update(con, lead_id, status="opted_out", next_followup_at=None)
            return db.row(con, lead_id)
        if lead["status"] == "opted_out":
            return lead
        alert = _handover(con, lead, "lead replied")
    messaging.alert_team(*alert)
    return alert[0]


def opt_out(token: str) -> bool:
    with db.connect() as con:
        r = con.execute("SELECT id FROM leads WHERE unsubscribe_token=?", (token,)).fetchone()
        if not r:
            return False
        db.update(con, r["id"], status="opted_out", next_followup_at=None)
        db.event(con, r["id"], "opted_out", "unsubscribe link")
        return True
