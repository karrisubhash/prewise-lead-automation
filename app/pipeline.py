"""The workflow: capture -> dedupe -> qualify -> score -> store -> act (book, follow up, park, hand over)."""
import hashlib
import json
import re
import secrets
from datetime import timedelta

from pydantic import BaseModel, Field, field_validator, model_validator

from . import config, db, llm, messaging, qualify
from .status import set_status

MAX_SEND_FAILURES = 3
MAX_AUTO_MESSAGES = 3


class LeadIn(BaseModel):
    """The single schema every source is normalised to."""
    name: str = Field("", max_length=120)
    email: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=30)
    instagram: str | None = Field(None, max_length=60)
    company: str | None = Field(None, max_length=120)
    message: str = Field("", max_length=4000)
    consent: bool = False
    external_id: str | None = Field(None, max_length=120)

    @model_validator(mode="before")
    @classmethod
    def contacts_from_message(cls, data):
        """A DM often carries the email or number in the text. Use it for contact and de-duplication."""
        if isinstance(data, dict):
            text = str(data.get("message") or "")
            if not data.get("email"):
                m = re.search(r"[\w.+-]+@[\w-]+(\.[\w-]+)*\.[a-z]{2,}", text, re.I)
                data = data | {"email": m.group(0)} if m else data
            if not data.get("phone"):
                m = re.search(r"(?<!\d)(\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)", text)
                data = data | {"phone": m.group(0)} if m else data
        return data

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

    @field_validator("instagram")
    @classmethod
    def clean_handle(cls, v):
        v = (v or "").strip().lstrip("@").lower()
        return v or None

    @model_validator(mode="after")
    def reachable(self):
        if not (self.email or self.phone or self.instagram):
            raise ValueError("an email, phone number or Instagram handle is required")
        return self


def _find(con, lead: LeadIn):
    if lead.email:
        r = con.execute("SELECT * FROM leads WHERE email=?", (lead.email,)).fetchone()
        if r:
            return dict(r)
    for column, value in (("phone", lead.phone), ("instagram", lead.instagram)):
        if value:
            # Same phone or handle but a different email is treated as a different person.
            for r in con.execute(f"SELECT * FROM leads WHERE {column}=?", (value,)):
                if not (lead.email and r["email"]):
                    return dict(r)
    return None


def _key(lead: LeadIn, source: str) -> str:
    """Delivery id if the sender gave one, else a hash of who said what, so repeats change nothing."""
    ident = lead.external_id or hashlib.sha256(
        f"{lead.email}|{lead.phone}|{lead.instagram}|{lead.message}".encode()).hexdigest()
    return f"{source}:{ident}"


def ingest(lead: LeadIn, source: str) -> dict:
    """Single entry point for every source. Safe to call twice with the same delivery."""
    key = _key(lead, source)
    with db.connect() as con:
        seen = con.execute("SELECT lead_id FROM seen_external WHERE key=?", (key,)).fetchone()
        if seen:
            return db.row(con, seen["lead_id"])

    # Model calls happen outside the database lock.
    facts, error = qualify.extract(lead.message)

    with db.connect() as con:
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
                      phone=old["phone"] or lead.phone, instagram=old["instagram"] or lead.instagram,
                      company=old["company"] or lead.company, consent=int(old["consent"] or lead.consent))
            db.event(con, lead_id, "merged_duplicate", source)
        else:
            t = db.stamp()
            lead_id = con.execute(
                "INSERT INTO leads(name,email,phone,instagram,company,sources,message,consent,unsubscribe_token,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (lead.name, lead.email, lead.phone, lead.instagram, lead.company, source, lead.message,
                 int(lead.consent), secrets.token_urlsafe(24), t, t)).lastrowid
            db.event(con, lead_id, "captured", source)
        con.execute("INSERT INTO seen_external(key, lead_id) VALUES(?,?)", (key, lead_id))
        if error:
            db.error(con, lead_id, "extract", error, lead.message)
        alert = _qualify_and_route(con, lead_id, facts, lead.message)

    if alert:
        messaging.alert_team(*alert)
    send_due(only=lead_id)
    with db.connect() as con:
        return db.row(con, lead_id)


def _merge(old: dict, new: qualify.Facts) -> qualify.Facts:
    """Keep what we already learned; a later message only adds to it."""
    if new.intent in ("other",) and old.get("intent") in ("buy", "explore"):
        new.intent = old["intent"]
    if new.timeline == "unknown":
        new.timeline = old.get("timeline", "unknown")
    for field in ("budget", "company", "location"):
        setattr(new, field, getattr(new, field) or old.get(field, ""))
    if new.decision_maker == "unknown":
        new.decision_maker = old.get("decision_maker", "unknown")
    if len(old.get("need_summary", "").split()) > len(new.need_summary.split()):
        new.need_summary = old["need_summary"]
    return new


def _qualify_and_route(con, lead_id: int, facts: qualify.Facts, message: str):
    lead = db.row(con, lead_id)
    old = json.loads(lead["facts"]) if lead["facts"] else None
    if old and facts.spam:
        # Junk sent under a known contact is logged and ignored; it cannot close or downgrade that lead.
        db.event(con, lead_id, "ignored", "spam message on an existing lead")
        db.audit(con, lead_id, message, facts.model_dump_json(), "unchanged", "ignored_spam", llm.model_name(), "-")
        return None
    if old:
        facts = _merge(old, facts)
    total, band, reasons = qualify.score(facts, lead["email"], lead["phone"], lead["company"])
    # A weaker or spam repeat must not downgrade what we already know about a real lead.
    if old and facts.manipulation and lead["score"] > total:
        total, band, reasons = lead["score"], lead["band"], json.loads(lead["reasons"])
    db.update(con, lead_id, facts=facts.model_dump_json(), score=total, band=band,
              confidence=facts.confidence, reasons=json.dumps(reasons))
    db.event(con, lead_id, "scored", {"score": total, "band": band, "confidence": facts.confidence,
                                      "method": facts.method})
    alert, action = _route(con, db.row(con, lead_id), facts)
    db.audit(con, lead_id, message, facts.model_dump_json(), f"{band} {total}", action,
             llm.model_name() if facts.method == "llm" else "rules",
             config.get("PROMPT_VERSION", qualify.DEFAULT_PROMPT) if facts.method == "llm" else "rules_v1")
    return alert


def _handover(con, lead: dict, reason: str):
    set_status(con, lead["id"], "handed_over", reason, handover_reason=reason, next_followup_at=None,
               plan=None, owner=config.get("TEAM_OWNER", "sales"))
    db.event(con, lead["id"], "handover", reason)
    return (db.row(con, lead["id"]), reason)


def _route(con, lead: dict, facts: qualify.Facts) -> tuple[tuple | None, str]:
    """Decide the next action. Returns (alert to send, action name)."""
    status, lead_id = lead["status"], lead["id"]
    if facts.opt_out:
        if status != "opted_out":
            set_status(con, lead_id, "opted_out", "asked in message", next_followup_at=None, plan=None)
        return None, "opted_out"
    if status in ("handed_over", "opted_out", "closed"):
        # A person already owns it, or they asked us to stop. Never restart automation.
        alert = (lead, "new message on an existing lead") if status == "handed_over" else None
        return alert, "no_automation"
    if status != "scored":
        set_status(con, lead_id, "scored")
    if facts.spam:
        set_status(con, lead_id, "closed", "spam", next_followup_at=None, plan=None)
        return None, "discarded_spam"
    reason = None
    if facts.complaint:
        reason = "complaint"
    elif facts.manipulation:
        reason = "possible prompt injection"
    elif facts.wants_human:
        reason = "asked for a person"
    elif facts.confidence < 0.5:
        reason = "low confidence"
    elif facts.intent == "support":
        reason = "support request"
    elif facts.budget and facts.intent != "buy" and facts.timeline != "later":
        # Protects hot-lead recall: money on the table is never left to automation when intent is unclear.
        reason = "budget stated but intent unclear"
    # An automatic message needs consent and a channel we can write to.
    reachable = lead["consent"] and (lead["email"] or lead["instagram"])
    if not reason and not reachable and lead["band"] != "cold":
        reason = "no consent or channel for messages, contact manually"
    if reason:
        return _handover(con, lead, reason), "handover: " + reason

    if lead["band"] == "hot":
        plan = "booking"
    elif messaging.missing_questions(facts.model_dump()) and (
            lead["band"] == "warm" or facts.intent == "buy"
            or (facts.intent == "other" and facts.confidence < 0.7)):
        plan = "clarify"
    elif lead["band"] == "warm":
        plan = "nurture"
    else:
        plan = None
    if plan is None or not reachable:
        set_status(con, lead_id, "parked", next_followup_at=None, plan=None)
        return None, "parked"
    if lead["plan"] == plan and lead["followups_sent"]:
        # They already have this message: keep the existing schedule instead of sending it again.
        set_status(con, lead_id, SENT_STATUS[plan])
        return None, "already_contacted"
    db.update(con, lead_id, plan=plan, next_followup_at=db.stamp())
    db.event(con, lead_id, "follow_up_scheduled", plan)
    alert = None
    if plan == "booking":
        db.update(con, lead_id, owner=config.get("TEAM_OWNER", "sales"))
        alert = (db.row(con, lead_id), "hot lead, booking invite going out")
    return alert, plan


SENT_STATUS = {"booking": "booking_offered", "clarify": "qualifying", "nurture": "follow_up_sent"}
WAITING = tuple(SENT_STATUS.values())


def send_due(only: int | None = None) -> int:
    """Send every message that is due. Each lead is claimed first so two workers cannot double-send."""
    delays = config.followup_delays()
    with db.connect() as con:
        sql = ("SELECT * FROM leads WHERE plan IS NOT NULL AND next_followup_at<=? "
               "AND status IN ('scored','qualifying','booking_offered','follow_up_sent')")
        args = [db.stamp()]
        if only:
            sql += " AND id=?"
            args.append(only)
        due = [dict(r) for r in con.execute(sql, args)]
        for lead in due:
            db.update(con, lead["id"], next_followup_at=db.stamp(db.now() + timedelta(minutes=10)))

    sent = 0
    for lead in due:
        step, plan = lead["followups_sent"], lead["plan"]
        if step >= min(len(delays), MAX_AUTO_MESSAGES):
            with db.connect() as con:
                if db.row(con, lead["id"])["plan"]:
                    set_status(con, lead["id"], "closed", "no reply after all messages",
                               next_followup_at=None, plan=None)
            continue
        body, method = messaging.draft(lead, step, plan, json.loads(lead["facts"]))
        with db.connect() as con:
            # They may have replied or unsubscribed while the draft was being written.
            if db.row(con, lead["id"])["plan"] != plan:
                continue
        try:
            delivery = messaging.deliver(lead, "About your enquiry", body)
        except Exception as exc:
            alert = None
            with db.connect() as con:
                failures = lead["send_failures"] + 1
                db.update(con, lead["id"], send_failures=failures,
                          next_followup_at=db.stamp(db.now() + timedelta(minutes=5 * 2 ** failures)))
                db.event(con, lead["id"], "send_failed", type(exc).__name__)
                db.error(con, lead["id"], "send", type(exc).__name__, body)
                if failures >= MAX_SEND_FAILURES:
                    alert = _handover(con, db.row(con, lead["id"]), "message delivery keeps failing")
            if alert:
                messaging.alert_team(*alert)
            continue
        with db.connect() as con:
            db.event(con, lead["id"], "follow_up_" + delivery,
                     {"step": step + 1, "plan": plan, "draft": method, "body": body})
            current = db.row(con, lead["id"])
            db.update(con, lead["id"], followups_sent=step + 1, send_failures=0)
            if current["plan"] == plan:
                gap = delays[step + 1] if step + 1 < len(delays) else delays[-1]
                set_status(con, lead["id"], SENT_STATUS[plan],
                           next_followup_at=db.stamp(db.now() + timedelta(minutes=gap)))
        sent += 1
    return sent


def record_reply(lead_id: int, text: str) -> dict | None:
    with db.connect() as con:
        lead = db.row(con, lead_id)
        if not lead:
            return None
        db.event(con, lead_id, "reply", text[:2000])
        if re.fullmatch(r"\s*(stop|unsubscribe|remove me)\W*", text, re.I):
            if lead["status"] != "opted_out":
                set_status(con, lead_id, "opted_out", "replied STOP", next_followup_at=None, plan=None)
            return db.row(con, lead_id)
        if lead["status"] in ("opted_out", "handed_over", "closed"):
            return lead
        choice = re.fullmatch(r"\s*(?:option\s*)?([1-9])\W*", text, re.I)
        if lead["status"] == "booking_offered" and choice and int(choice[1]) <= len(messaging.slots()):
            slot = messaging.slots()[int(choice[1]) - 1]
            db.update(con, lead_id, booked_slot=slot)
            db.event(con, lead_id, "meeting_requested",
                     f"{slot} on {config.get('MEETING_TOOL', 'Google Meet')}")
            alert = _handover(con, db.row(con, lead_id), f"meeting chosen: {slot}, send the invite")
            answered = False
        else:
            answered = lead["status"] == "qualifying"
            if not answered:
                alert = _handover(con, lead, "lead replied")
    if answered:  # an answer to our question: score again with the new information
        facts, error = qualify.extract(text)
        with db.connect() as con:
            db.update(con, lead_id, message=(lead["message"] + "\n---\n" + text)[-8000:], plan=None,
                      next_followup_at=None)
            if error:
                db.error(con, lead_id, "extract", error, text)
            alert = _qualify_and_route(con, lead_id, facts, text)
        send_due(only=lead_id)
    if alert:
        messaging.alert_team(*alert)
    with db.connect() as con:
        return db.row(con, lead_id)


def opt_out(token: str) -> bool:
    with db.connect() as con:
        r = con.execute("SELECT id, status FROM leads WHERE unsubscribe_token=?", (token,)).fetchone()
        if not r:
            return False
        if r["status"] != "opted_out":
            set_status(con, r["id"], "opted_out", "unsubscribe link", next_followup_at=None, plan=None)
        return True
