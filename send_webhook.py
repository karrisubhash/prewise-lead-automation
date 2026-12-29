"""Send a signed test lead: python send_webhook.py [base_url]"""
import hashlib
import hmac
import json
import os
import sys

import httpx

base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
raw = json.dumps({"name": "Kiran", "phone": "9123456780", "email": "kiran@urbanfit.in", "company": "UrbanFit",
                  "message": "Saw your ad. Can we schedule a call about gym lead generation?",
                  "consent": True, "external_id": "ad-1001"}).encode()
sig = "sha256=" + hmac.new(os.environ["WEBHOOK_SECRET"].encode(), raw, hashlib.sha256).hexdigest()
r = httpx.post(base + "/webhooks/inbound", content=raw, headers={"X-Signature": sig}, timeout=30)
print(r.status_code, r.text)
