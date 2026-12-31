"""Outbound messages (approved templates, or constrained generation) and team alerts."""
import logging
import re
import smtplib
from email.message import EmailMessage

import httpx

from . import config, llm
from .qualify import PROMPTS

log = logging.getLogger("leads")

QUESTIONS = {
    "need": "What would you like help with?",
    "timeline": "When would you like to get started?",
    "budget": "Do you have a rough budget in mind?",
}

FOLLOWUPS = {
    "booking": [
        "Thanks for getting in touch. It sounds worth a proper conversation. Reply with the number of a time "
        "that suits you for a consultation on {tool}:\n{slots}",
        "Just checking which of these times suits you. Reply with the number:\n{slots}",
        "This is our last note for now. Reply whenever you would like to set up a call.",
    ],
    "nurture": [
        "Thanks for getting in touch. We have noted your enquiry. Whenever you are ready, reply here with your "
        "goal and timeline and we will suggest a sensible next step.",
        "Following up on your enquiry. If it is still on your list, reply with a good time for a short call.",
        "This is our last note for now. Reply whenever you are ready and we will pick it up from there.",
    ],
    "clarify": [
        "Thanks for getting in touch. So that we can point you the right way: {questions}",
        "Following up on our question above. Reply when you have a moment.",
        "This is our last note for now. Reply whenever you are ready.",
    ],
}

# A generated message may not make promises, quote money, name times or carry links.
UNSAFE = re.compile(r"https?://|www\.|₹|\$|\b(guarantee\w*|free|discount|refund|\d+%|today|tomorrow|available)\b", re.I)


def slots() -> list[str]:
    """Only times the team has approved are ever offered."""
    return [s.strip() for s in config.get("MEETING_SLOTS", "Tue 11:00 IST;Wed 15:00 IST;Thu 17:00 IST").split(";")]


def missing_questions(facts: dict) -> str:
    missing = []
    if facts.get("intent") not in ("buy", "explore"):
        missing.append("need")
    if facts.get("timeline", "unknown") == "unknown":
        missing.append("timeline")
    if not facts.get("budget"):
        missing.append("budget")
    return " ".join(QUESTIONS[k] for k in missing[:2])


def draft(lead: dict, step: int, plan: str, facts: dict) -> tuple[str, str]:
    body = FOLLOWUPS[plan][min(step, 2)].format(
        tool=config.get("MEETING_TOOL", "Google Meet"),
        slots="\n".join(f"{i}. {s}" for i, s in enumerate(slots(), 1)),
        questions=missing_questions(facts))
    method = "template"
    if llm.available() and step == 0 and plan == "nurture" and lead.get("message"):
        try:
            data = llm.chat_json((PROMPTS / "draft_v1.txt").read_text(encoding="utf-8"),
                                 f"<enquiry>\n{lead['message'][:2000]}\n</enquiry>")
            text = str(data.get("body", "")).strip()
            if text and len(text) <= 500 and not UNSAFE.search(text):
                body, method = text, "llm"
        except Exception as exc:
            log.warning("LLM draft failed, using template: %s", type(exc).__name__)
    first = (lead.get("name") or "there").split()[0][:40]
    footer = "Reply STOP to opt out."
    if lead.get("email"):
        footer = f"Unsubscribe: {config.get('PUBLIC_URL', 'http://localhost:8000')}/unsubscribe/{lead['unsubscribe_token']}"
    return f"Hi {first},\n\n{body}\n\nThe team\n\n{footer}", method


def deliver(lead: dict, subject: str, body: str) -> str:
    """Email over SMTP if configured. Everything else is a dry run that is only recorded."""
    host = config.get("SMTP_HOST")
    if not lead.get("email") or not host:
        return "dry_run"  # Instagram replies need Meta app approval, so they are simulated.
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.get("SMTP_FROM"), lead["email"], subject
    msg.set_content(body)
    with smtplib.SMTP(host, int(config.get("SMTP_PORT", "587")), timeout=20) as s:
        s.starttls()
        s.login(config.get("SMTP_USER"), config.get("SMTP_PASSWORD"))
        s.send_message(msg)
    return "sent"


def alert_team(lead: dict, reason: str):
    """Slack/Discord-style webhook. The dashboard queue is the source of truth, so failures only log."""
    url = config.get("ALERT_WEBHOOK_URL")
    if not url:
        return
    text = f"Lead #{lead['id']} needs a person ({reason}). Score {lead['score']}, {lead['band']}."
    try:
        httpx.post(url, json={"text": text, "content": text}, timeout=10).raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("Team alert failed: %s", type(exc).__name__)
