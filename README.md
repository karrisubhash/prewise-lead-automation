# Lead automation: capture, qualify, score, follow up or hand over

Enquiries from Instagram and a website are normalised, de-duplicated, qualified, scored, stored, and then
either booked, followed up, parked or handed to a person.

**Demo video:** https://karrisubhash.github.io/prewise-lead-automation/demo/

| Document | What is in it |
|---|---|
| [Architecture and design](docs/DESIGN.md) | Workflow diagram, status flow, reliability, guardrails, assumptions, limits |
| [Scoring rubric](docs/RUBRIC.md) | Hot / Warm / Cold, signals and weights |
| [Prompt pack](docs/PROMPTS.md) | Versioned prompts and schema |
| [Evaluation report](docs/EVALUATION.md) | Dataset, metrics, comparison, failure analysis |
| [Mini PRD](docs/PRD.md) | Users, automation boundary, metrics, risks |
| [Reflection](docs/REFLECTION.md) | Limitations, cost and latency, next steps |

## Setup and run

Python 3.13.

```bash
pip install -r requirements.txt
export ADMIN_TOKEN=demo WEBHOOK_SECRET=demo-secret     # PowerShell: $env:ADMIN_TOKEN="demo"
uvicorn app.main:app
```

- Website form: http://localhost:8000
- Dashboard: http://localhost:8000/dashboard (admin token, then import `sample/leads.csv`)
- Signed webhook: `python send_webhook.py`
- Simulated Instagram DM, comment and lead form: `python send_instagram.py`

Docker: `docker build -t leads . && docker run -p 8000:8000 --env-file .env leads`

[.env.example](.env.example) lists every setting. Without `LLM_API_KEY` the keyword rules qualify leads.
Without `SMTP_HOST` messages are recorded as dry runs and nothing is sent.

## Test and evaluate

```bash
python -m pytest -q           # workflow, safety and reliability behaviour
python evals/run_evals.py     # 40 labelled leads -> evals/results.json and docs/EVALUATION_RESULTS.md
```

## Sources

| Source | Entry point | Authentication |
|---|---|---|
| Website form | `POST /api/leads/form` | honeypot and rate limit |
| Instagram DM, comment, lead form (simulated) | `POST /webhooks/instagram` | HMAC signature |
| Generic webhook | `POST /webhooks/inbound` | HMAC signature |
| CSV import | `POST /api/import/csv` | admin token |

A real Instagram integration needs Meta app approval, so Instagram payloads are replayed and replies to
Instagram users are logged, not sent.

## AI assistance

Built with Claude Code as an AI coding assistant, which wrote much of the code, the synthetic dataset and
the first drafts of these documents. 
