import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads(
  id INTEGER PRIMARY KEY,
  name TEXT, email TEXT, phone TEXT, instagram TEXT, company TEXT,
  sources TEXT NOT NULL,
  message TEXT,
  consent INTEGER NOT NULL DEFAULT 0,
  facts TEXT,
  score INTEGER NOT NULL DEFAULT 0,
  band TEXT,
  confidence REAL,
  reasons TEXT,
  owner TEXT NOT NULL DEFAULT 'automation',
  plan TEXT,
  booked_slot TEXT,
  status TEXT NOT NULL DEFAULT 'new',
  handover_reason TEXT,
  followups_sent INTEGER NOT NULL DEFAULT 0,
  send_failures INTEGER NOT NULL DEFAULT 0,
  next_followup_at TEXT,
  unsubscribe_token TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS leads_email ON leads(email) WHERE email IS NOT NULL;
CREATE INDEX IF NOT EXISTS leads_phone ON leads(phone);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, at TEXT NOT NULL,
  kind TEXT NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS seen_external(key TEXT PRIMARY KEY, lead_id INTEGER);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, lead_id INTEGER, at TEXT NOT NULL,
  input TEXT, model_output TEXT, decision TEXT, action TEXT, model TEXT, prompt_version TEXT
);
CREATE TABLE IF NOT EXISTS errors(
  id INTEGER PRIMARY KEY, lead_id INTEGER, at TEXT NOT NULL, stage TEXT NOT NULL, error TEXT, payload TEXT
);
"""


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp(dt: datetime | None = None) -> str:
    return (dt or now()).isoformat(timespec="seconds")


@contextmanager
def connect():
    """One transaction. The lock keeps read-then-write steps (dedupe, claiming) atomic."""
    with LOCK:
        con = sqlite3.connect(config.get("DB_PATH", "leads.db"), timeout=10)
        con.row_factory = sqlite3.Row
        try:
            con.executescript(SCHEMA)
            with con:
                yield con
        finally:
            con.close()


def event(con, lead_id: int, kind: str, detail=""):
    if not isinstance(detail, str):
        detail = json.dumps(detail)
    con.execute("INSERT INTO events(lead_id, at, kind, detail) VALUES(?,?,?,?)",
                (lead_id, stamp(), kind, detail))


def update(con, lead_id: int, **fields):
    fields["updated_at"] = stamp()
    columns = ", ".join(f"{k}=?" for k in fields)
    con.execute(f"UPDATE leads SET {columns} WHERE id=?", (*fields.values(), lead_id))


def row(con, lead_id: int) -> dict | None:
    r = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    return dict(r) if r else None


def mask(text: str) -> str:
    """Hide emails and phone numbers before text goes to logs or the audit trail."""
    text = re.sub(r"([\w.+-])[\w.+-]*@([\w-]+\.[\w.]+)", r"\1***@\2", text or "")
    return re.sub(r"\+?\d[\d\s-]{6,}\d(?=\d\d\b)", "******", text)


def audit(con, lead_id, message: str, output: str, decision: str, action: str, model: str, version: str):
    con.execute("INSERT INTO audit(lead_id, at, input, model_output, decision, action, model, prompt_version) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (lead_id, stamp(), mask(message)[:2000], mask(output), decision, action, model, version))


def error(con, lead_id, stage: str, error_name: str, payload: str = ""):
    con.execute("INSERT INTO errors(lead_id, at, stage, error, payload) VALUES(?,?,?,?,?)",
                (lead_id, stamp(), stage, error_name, mask(payload)[:2000]))
