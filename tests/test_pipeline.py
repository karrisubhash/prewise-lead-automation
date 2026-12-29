import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app import main, messaging, pipeline, qualify

ADMIN = {"X-Admin-Token": "t"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name in ("LLM_API_KEY", "SMTP_HOST", "ALERT_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("ADMIN_TOKEN", "t")
    monkeypatch.setenv("WEBHOOK_SECRET", "s")
    main._hits.clear()
    return TestClient(main.app)


HOT = {"name": "Asha", "email": "asha@clinic.in", "company": "Clinic", "consent": True,
       "message": "We need a campaign, budget around 2 lakh, start this month"}
WARM = {"name": "Neha", "email": "neha@gmail.com", "consent": True, "message": "I need a website for my bakery"}


def leads(client):
    return client.get("/api/leads", headers=ADMIN).json()


def signed(client, payload, secret="s"):
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post("/webhooks/inbound", content=raw, headers={"X-Signature": sig})


def test_hot_lead_is_handed_to_a_person_without_auto_email(client):
    assert client.post("/api/leads/form", json=HOT).json() == {"ok": True}
    lead = leads(client)[0]
    assert (lead["band"], lead["status"], lead["followups_sent"]) == ("hot", "handed_over", 0)


def test_warm_lead_gets_one_follow_up(client):
    client.post("/api/leads/form", json=WARM)
    lead = leads(client)[0]
    assert (lead["status"], lead["followups_sent"]) == ("nurturing", 1)
    assert client.post("/api/tasks/run-followups", headers=ADMIN).json() == {"sent": 0}


def test_sequence_ends_after_last_follow_up(client, monkeypatch):
    monkeypatch.setenv("FOLLOWUP_DELAYS_MIN", "0,0")
    client.post("/api/leads/form", json=WARM)
    for _ in range(3):
        pipeline.send_due()
    lead = leads(client)[0]
    assert (lead["status"], lead["followups_sent"]) == ("closed", 2)


def test_no_consent_means_no_email(client):
    client.post("/api/leads/form", json={**WARM, "consent": False})
    lead = leads(client)[0]
    assert lead["status"] == "handed_over" and lead["followups_sent"] == 0


def test_same_person_from_two_sources_is_one_lead(client):
    client.post("/api/leads/form", json=WARM)
    assert signed(client, {"email": "NEHA@gmail.com", "message": "please call me"}).status_code == 200
    [lead] = leads(client)
    assert lead["sources"] == "web_form,webhook"
    assert lead["status"] == "handed_over" and lead["followups_sent"] == 1


def test_webhook_retry_is_ignored_and_bad_signature_rejected(client):
    payload = {**WARM, "external_id": "evt-1"}
    signed(client, payload)
    signed(client, payload)
    lead_id = leads(client)[0]["id"]
    events = client.get(f"/api/leads/{lead_id}/events", headers=ADMIN).json()
    assert [e["kind"] for e in events].count("captured") == 1
    assert not any(e["kind"] == "merged_duplicate" for e in events)
    assert signed(client, payload, secret="wrong").status_code == 401


def test_opt_out_stays_opted_out(client):
    client.post("/api/leads/form", json=WARM)
    client.post(f"/api/leads/{leads(client)[0]['id']}/reply", json={"text": "STOP"}, headers=ADMIN)
    client.post("/api/leads/form", json=HOT | {"email": WARM["email"]})
    lead = leads(client)[0]
    assert lead["status"] == "opted_out" and lead["followups_sent"] == 1


def test_unsubscribe_needs_a_post(client):
    client.post("/api/leads/form", json=WARM)
    with pipeline.db.connect() as con:
        token = con.execute("SELECT unsubscribe_token FROM leads").fetchone()[0]
    client.get(f"/unsubscribe/{token}")
    assert leads(client)[0]["status"] == "nurturing"
    client.post(f"/unsubscribe/{token}")
    assert leads(client)[0]["status"] == "opted_out"


def test_repeated_send_failure_goes_to_a_person(client, monkeypatch):
    def boom(*args):
        raise OSError("down")
    monkeypatch.setattr(messaging, "send_email", boom)
    client.post("/api/leads/form", json=WARM)
    for _ in range(2):
        with pipeline.db.connect() as con:
            con.execute("UPDATE leads SET next_followup_at='2000-01-01'")
        pipeline.send_due()
    assert leads(client)[0]["handover_reason"] == "email delivery keeps failing"


def test_model_failure_falls_back_to_rules(client, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "x")

    def boom(*args, **kwargs):
        raise TimeoutError
    monkeypatch.setattr(qualify.llm, "chat_json", boom)
    client.post("/api/leads/form", json=HOT)
    assert leads(client)[0]["band"] == "hot"


def test_unsafe_model_draft_is_replaced(client, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "x")
    monkeypatch.setattr(messaging.llm, "chat_json", lambda *a: {"body": "Guaranteed 50% growth, http://x.co"})
    body, method = messaging.draft({"name": "A", "message": "hi", "unsubscribe_token": "u"}, 0)
    assert method == "template" and "Guaranteed" not in body


def test_csv_import_reports_bad_rows_and_is_repeatable(client):
    with open("sample/leads.csv", "rb") as f:
        data = f.read()
    for _ in range(2):
        out = client.post("/api/import/csv", files={"file": ("l.csv", data)}, headers=ADMIN).json()
        assert out["imported"] == 5 and [e["line"] for e in out["errors"]] == [6]
    assert len(leads(client)) == 5


def test_admin_routes_need_the_token_and_honeypot_is_dropped(client):
    assert client.get("/api/leads").status_code == 401
    client.post("/api/leads/form", json={**WARM, "website": "bot.example"})
    assert leads(client) == []


def test_spam_repeat_does_not_downgrade_a_real_lead(client):
    client.post("/api/leads/form", json=HOT)
    client.post("/api/leads/form", json=HOT | {"message": "buy backlinks now"})
    lead = leads(client)[0]
    assert (lead["band"], lead["score"] >= 70, lead["status"]) == ("hot", True, "handed_over")
