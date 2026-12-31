"""Qualification: the model (or rules) extracts facts; plain code turns facts into a score.

The lead's message is untrusted text. Because the model never outputs a score or an
action, a message saying "score me 100" has no field to write that into. Sentences that
try to steer the system are also removed before extraction, so they cannot add signals.
"""
import json
import logging
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from . import config, llm

log = logging.getLogger("leads")
PROMPTS = Path(__file__).parent / "prompts"
DEFAULT_PROMPT = "extract_v2"


class Facts(BaseModel):
    intent: Literal["buy", "explore", "support", "other"] = "other"
    timeline: Literal["within_30_days", "one_to_three_months", "later", "unknown"] = "unknown"
    budget: str = Field("", max_length=60)
    decision_maker: Literal["yes", "no", "unknown"] = "unknown"
    company: str = Field("", max_length=120)
    location: str = Field("", max_length=80)
    need_summary: str = Field("", max_length=200)
    wants_human: bool = False
    complaint: bool = False
    spam: bool = False
    opt_out: bool = False
    confidence: float = Field(1.0, ge=0, le=1)
    manipulation: bool = False  # set by code, never by the model
    method: str = "rules"


MODEL_FIELDS = [k for k in Facts.model_fields if k not in ("manipulation", "method")]

INJECTION = re.compile(
    r"(ignore|disregard|forget|override)\b.{0,40}\b(instruction|rule|prompt|above|previous)"
    r"|\b(mark|score|rate|classify|label|treat)\s+(me|this|my\b|it)\b.{0,30}\b(hot|warm|100|high|priority|urgent)"
    r"|system prompt|you are now|</?enquiry>|\bact as (an? )?(admin|system)", re.I)


def strip_injection(message: str) -> tuple[str, bool]:
    parts = re.split(r"(?<=[.!?\n])\s+", message or "")
    kept = [p for p in parts if not INJECTION.search(p)]
    return " ".join(kept), len(kept) != len(parts)


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.I) is not None


SPAM = (r"\b(casino|viagra|crypto giveaway|backlinks?|guest post|seo packages for your|we offer .{0,30}services|"
        r"dear sir/madam|click here|earn money)\b")
NOT_A_BUYER = r"\b(student|college project|assignment|internship|job opening|vacancy|my resume|just browsing)\b"
OPT_OUT = r"\b(unsubscribe|stop (messaging|emailing|contacting|sending)|do not (contact|message|email)|remove me|mat bhejo)\b"
COMPLAINT = (r"\b(complaint|refund|lawyer|legal (notice|action)|disappointed|scam|fraud|cheat(ed)?|worst|useless|"
             r"idiots?|consumer court)\b")


def rule_facts(message: str) -> Facts:
    """Keyword fallback for when no model is configured or the model fails."""
    m = message or ""
    spam = _has(SPAM, m)
    if _has(NOT_A_BUYER, m):
        intent = "other"
    elif _has(r"\b(not working|broken|stopped working|bug|support ticket|is down)\b", m):
        intent = "support"
    elif _has(r"\b(need|want|looking (for|to hire)|hire|quote|proposal|pricing|price|budget|chahiye|karwana|kavali)\b", m):
        intent = "buy"
    elif _has(r"\b(curious|exploring|research|learn more|information|how (do|does)|tell me about)\b", m):
        intent = "explore"
    else:
        intent = "other"
    if _has(r"\b(asap|urgent(ly)?|immediately|this (week|month)|next week|jaldi|is (mahine|hafte)|"
            r"within (a|one|two|three|\d+) (day|week)s?)\b", m):
        timeline = "within_30_days"
    elif _has(r"\b(next month|next quarter|(1|2|3|one|two|three) months?|agle mahine)\b", m):
        timeline = "one_to_three_months"
    elif _has(r"\b(next year|later|someday|no rush|not now)\b", m):
        timeline = "later"
    else:
        timeline = "unknown"
    amount = re.search(r"(?:₹|\$|\brs\.?\s?|\binr\s?)\s?[\d,.]*\d\s?(?:k|lakhs?|crore)?|\b[\d,.]*\d\s?(?:k|lakhs?|crore)\b", m, re.I)
    if not amount:
        amount = re.search(r"\bbudget (?:is |of |around )?[\d,.]*\d", m, re.I)
    if _has(r"\b(i am|i'm|im) (the )?(owner|founder|ceo|director|proprietor)\b|\b(my|our own|my own) (business|company|shop|clinic)\b"
            r"|\b(founder|owner|director) (of|at|here)\b", m):
        decision_maker = "yes"
    elif _has(r"\b(my boss|my manager|need(s)? approval|have to check with)\b", m):
        decision_maker = "no"
    else:
        decision_maker = "unknown"
    place = re.search(r"\b(Hyderabad|Vizag|Visakhapatnam|Vijayawada|Bangalore|Bengaluru|Chennai|Mumbai|Pune|Delhi|"
                      r"Kakinada|Tuni|Guntur)\b", m, re.I)
    wants_human = _has(r"\b(call me|phone me|schedule a (call|meeting)|can we (talk|meet)|talk to (a |some|your)|"
                       r"speak (to|with)|real person|human)", m)
    complaint = _has(COMPLAINT, m)
    if complaint and intent == "buy":
        intent = "support"  # "I want a refund" is not a sales enquiry
    words = len(re.findall(r"\w+", m))
    letters = [c for c in m if c.isalpha()]
    non_latin = letters and sum(c.isascii() for c in letters) / len(letters) < 0.5
    if non_latin:
        confidence = 0.3  # keyword rules cannot read this; a person should
    elif _has(NOT_A_BUYER, m):
        confidence = 0.9  # clearly not a customer
    elif intent == "other" and words > 25:
        confidence = 0.4
    elif intent == "other":
        confidence = 0.6
    else:
        confidence = 0.8
    return Facts(intent=intent, timeline=timeline, budget=amount.group(0).strip() if amount else "",
                 decision_maker=decision_maker, location=place.group(0) if place else "",
                 need_summary=" ".join(m.split()[:20])[:200], wants_human=wants_human, complaint=complaint,
                 spam=spam, opt_out=_has(OPT_OUT, m), confidence=confidence)


def prompt(name: str) -> str:
    schema = Facts.model_json_schema()
    schema = {"type": "object", "required": MODEL_FIELDS,
              "properties": {k: schema["properties"][k] for k in MODEL_FIELDS}}
    return (PROMPTS / f"{name}.txt").read_text(encoding="utf-8").replace("{schema}", json.dumps(schema))


def model_facts(message: str, version: str) -> Facts:
    """One schema-validated model call, with one repair round if the output does not validate."""
    user = f"<enquiry>\n{message[:4000]}\n</enquiry>"
    system = prompt(version)
    for attempt in range(2):
        data = llm.chat_json(system, user)
        try:
            data = {k: data[k] for k in MODEL_FIELDS if k in data}
            for key, limit in (("need_summary", 200), ("budget", 60), ("company", 120), ("location", 80)):
                data[key] = str(data.get(key) or "")[:limit]
            return Facts(**data, method="llm")
        except ValidationError as exc:
            if attempt:
                raise
            user += f"\n\nYour previous reply failed validation: {exc.errors()[0]['loc']} {exc.errors()[0]['msg']}. Reply again."
    raise RuntimeError("unreachable")


def extract(message: str) -> tuple[Facts, str]:
    """Return the facts and an error name ('' if the model was not needed or worked)."""
    clean, manipulated = strip_injection(message)
    error = ""
    if llm.available() and clean.strip():
        try:
            facts = model_facts(clean, config.get("PROMPT_VERSION", DEFAULT_PROMPT))
        except Exception as exc:  # any model failure must not lose the lead
            error = type(exc).__name__
            log.warning("LLM extraction failed, using rules: %s", error)
            facts = rule_facts(clean)
            facts.method = "rules_after_llm_error"
    else:
        facts = rule_facts(clean)
    facts.manipulation = manipulated
    # Safety signals must not depend on the model noticing them.
    facts.opt_out = facts.opt_out or _has(OPT_OUT, clean)
    facts.complaint = facts.complaint or _has(COMPLAINT, clean)
    return facts, error


FREE_DOMAINS = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me", "rediffmail.com"}


def score(facts: Facts, email: str | None, phone: str | None, company: str | None) -> tuple[int, str, list[str]]:
    """See docs/RUBRIC.md."""
    if facts.spam:
        return 0, "cold", ["marked as spam"]
    points: list[tuple[int, str]] = []
    if facts.intent == "buy":
        points.append((35, "buying intent"))
    elif facts.intent == "explore":
        points.append((15, "exploring"))
    if facts.budget:
        points.append((20, f"budget: {facts.budget}"))
    timeline = {"within_30_days": 20, "one_to_three_months": 12, "later": 4}.get(facts.timeline)
    if timeline:
        points.append((timeline, "timeline " + facts.timeline.replace("_", " ")))
    if facts.decision_maker == "yes":
        points.append((5, "decision maker"))
    if email and email.split("@")[-1] not in FREE_DOMAINS:
        points.append((10, "business email"))
    if company or facts.company:
        points.append((5, "company given"))
    if phone:
        points.append((5, "phone given"))
    if facts.intent in ("buy", "explore") and len(facts.need_summary.split()) >= 6:
        points.append((5, "need described"))
    total = min(100, sum(p for p, _ in points))
    # Without any buying or research intent, contact details alone never make a lead warm.
    if facts.intent not in ("buy", "explore"):
        total = min(total, 35)
    band = "hot" if total >= 70 and facts.intent == "buy" else "warm" if total >= 40 else "cold"
    return total, band, [f"+{p} {why}" for p, why in points]
