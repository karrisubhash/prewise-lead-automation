import asyncio
import csv
import hashlib
import hmac
import io
import json
import logging
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field, ValidationError

from . import config, db, instagram, pipeline
from .status import InvalidTransition, set_status

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("leads")
STATIC = Path(__file__).parent / "static"


async def worker():
    while True:
        try:
            await asyncio.to_thread(pipeline.send_due)
        except Exception:
            log.exception("follow-up worker failed")
        await asyncio.sleep(int(config.get("WORKER_SECONDS", "30")))


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not config.get("ADMIN_TOKEN"):
        log.warning("ADMIN_TOKEN is not set. Temporary token: %s", config.admin_token())
    task = asyncio.create_task(worker())
    yield
    task.cancel()


app = FastAPI(title="Lead automation", lifespan=lifespan)


def admin(x_admin_token: str = Header("")):
    if not hmac.compare_digest(x_admin_token.encode(), config.admin_token().encode()):
        raise HTTPException(401, "wrong or missing admin token")


_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(request: Request):
    q = _hits[request.client.host if request.client else "?"]
    t = time.monotonic()
    while q and t - q[0] > 60:
        q.popleft()
    if len(q) >= 10:
        raise HTTPException(429, "too many requests, try again in a minute")
    q.append(t)


@app.get("/", include_in_schema=False)
def form_page():
    return FileResponse(STATIC / "form.html")


@app.get("/dashboard", include_in_schema=False)
def dashboard_page():
    return FileResponse(STATIC / "dashboard.html")


@app.get("/health")
def health():
    return {"ok": True}


class FormLead(pipeline.LeadIn):
    website: str = ""  # honeypot: hidden on the page, so only bots fill it


# Source 1: website form
@app.post("/api/leads/form", dependencies=[Depends(rate_limit)])
def from_form(lead: FormLead):
    if not lead.website:
        lead.external_id = None
        pipeline.ingest(lead, "web_form")
    return {"ok": True}  # the score is internal; never tell the visitor


async def verified_body(request: Request, x_signature: str = Header("")) -> bytes:
    secret = config.get("WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(503, "webhook secret is not configured")
    raw = await request.body()
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), x_signature.encode()):
        raise HTTPException(401, "bad signature")
    return raw


def queue_error(stage: str, error: str, payload: str):
    with db.connect() as con:
        db.error(con, None, stage, error, payload)


async def store(lead: pipeline.LeadIn, source: str, raw: bytes) -> dict:
    """Run the workflow. A failed database write goes to the error queue and the sender is asked to retry."""
    try:
        result = await asyncio.to_thread(pipeline.ingest, lead, source)
    except sqlite3.Error as exc:
        log.error("CRM write failed: %s", type(exc).__name__)
        Path("dead_letter.jsonl").open("a", encoding="utf-8").write(raw.decode("utf-8", "replace") + "\n")
        raise HTTPException(503, "could not store the lead, retry later")
    return {"id": result["id"], "status": result["status"]}


# Source 2: signed webhook (ad lead forms, chat tools, Zapier, n8n)
@app.post("/webhooks/inbound")
async def from_webhook(raw: bytes = Depends(verified_body)):
    try:
        lead = pipeline.LeadIn.model_validate_json(raw)
    except ValidationError as exc:
        queue_error("validate", "ValidationError", raw.decode("utf-8", "replace"))
        raise HTTPException(422, [e["msg"] for e in exc.errors()])
    return await store(lead, "webhook", raw)


# Source 3: Instagram-style payloads (DM, comment, lead form)
@app.post("/webhooks/instagram")
async def from_instagram(raw: bytes = Depends(verified_body)):
    try:
        lead = instagram.normalise(json.loads(raw))
    except (ValueError, KeyError, TypeError) as exc:
        queue_error("validate", type(exc).__name__, raw.decode("utf-8", "replace"))
        raise HTTPException(422, "not a recognised Instagram payload")
    return await store(lead, "instagram_" + json.loads(raw)["type"], raw)


# Source 4: CSV import (event lists, exports)
@app.post("/api/import/csv", dependencies=[Depends(admin)])
def from_csv(file: UploadFile):
    data = file.file.read(1_000_001)
    if len(data) > 1_000_000:
        raise HTTPException(413, "file is larger than 1 MB")
    imported, errors = 0, []
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig", errors="replace")))
    for number, row in enumerate(reader, start=2):
        try:
            values = {k: (v or "").strip() for k, v in row.items() if k in pipeline.LeadIn.model_fields}
            values["consent"] = values.get("consent", "").lower() in ("yes", "true", "1")
            values["external_id"] = values.get("external_id") or hashlib.sha256(
                repr(sorted(values.items())).encode()).hexdigest()[:32]
            pipeline.ingest(pipeline.LeadIn(**values), "csv")
            imported += 1
        except ValidationError as exc:
            errors.append({"line": number, "error": exc.errors()[0]["msg"]})
    return {"imported": imported, "errors": errors}


@app.get("/api/leads", dependencies=[Depends(admin)])
def list_leads():
    with db.connect() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM leads ORDER BY status='handed_over' DESC, score DESC, id DESC LIMIT 200")]
    for r in rows:
        r.pop("unsubscribe_token")
    return rows


@app.get("/api/leads/{lead_id}/events", dependencies=[Depends(admin)])
def lead_events(lead_id: int):
    with db.connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM events WHERE lead_id=? ORDER BY id", (lead_id,))]


class Reply(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@app.get("/api/errors", dependencies=[Depends(admin)])
def list_errors():
    with db.connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM errors ORDER BY id DESC LIMIT 200")]


@app.get("/api/audit", dependencies=[Depends(admin)])
def list_audit():
    with db.connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200")]


@app.post("/api/leads/{lead_id}/reply", dependencies=[Depends(admin)])
def reply(lead_id: int, body: Reply):
    lead = pipeline.record_reply(lead_id, body.text)
    if not lead:
        raise HTTPException(404, "no such lead")
    return {"status": lead["status"]}


@app.post("/api/leads/{lead_id}/close", dependencies=[Depends(admin)])
def close(lead_id: int):
    with db.connect() as con:
        if not db.row(con, lead_id):
            raise HTTPException(404, "no such lead")
        try:
            set_status(con, lead_id, "closed", "by team", next_followup_at=None, plan=None)
        except InvalidTransition as exc:
            raise HTTPException(409, str(exc))
    return {"status": "closed"}


@app.post("/api/tasks/run-followups", dependencies=[Depends(admin)])
def run_followups():
    return {"sent": pipeline.send_due()}


# GET only shows a button: mail scanners open links, and that must not unsubscribe anyone.
@app.get("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe_page(token: str):
    return '<form method="post"><p>Stop follow-up emails?</p><button>Unsubscribe</button></form>'


@app.post("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe(token: str):
    if not pipeline.opt_out(token):
        raise HTTPException(404, "unknown link")
    return "<p>You will not receive further emails.</p>"
