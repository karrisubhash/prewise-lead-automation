"""Replay simulated Instagram payloads: python send_instagram.py [base_url]"""
import hashlib
import hmac
import json
import os
import sys
from pathlib import Path

import httpx

base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
for payload in json.loads((Path(__file__).parent / "sample" / "instagram.json").read_text(encoding="utf-8")):
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(os.environ["WEBHOOK_SECRET"].encode(), raw, hashlib.sha256).hexdigest()
    r = httpx.post(base + "/webhooks/instagram", content=raw, headers={"X-Signature": sig}, timeout=60)
    print(payload["type"], r.status_code, r.text)
