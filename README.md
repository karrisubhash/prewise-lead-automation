# Lead capture and follow-up automation

Captures leads from three sources, removes duplicates, qualifies and scores them, stores them, then
either follows up by email or hands the lead to a person.

**Demo video (1 minute):** https://karrisubhash.github.io/prewise-lead-automation/demo/

```
web form ─┐
webhook  ─┼─> validate ─> dedupe ─> extract facts ─> score ─> store ─> route
CSV      ─┘              (email/phone) (LLM or rules) (code)             ├─ spam      -> discard
                                                                         ├─ hot / asks for a person /
                                                                         │  complaint / unsure -> hand over
                                                                         └─ warm, cold -> follow-up sequence
                                                                                  reply -> hand over
                                                                                  STOP / unsubscribe -> stop
```

## Run it

```bash
pip install -r requirements.txt
# bash; in PowerShell use $env:ADMIN_TOKEN="demo"
export ADMIN_TOKEN=demo WEBHOOK_SECRET=demo-secret
uvicorn app.main:app
```

- Lead form: http://localhost:8000
- Dashboard: http://localhost:8000/dashboard (enter the admin token, then import `sample/leads.csv`)
- Webhook: `python send_webhook.py`

Docker: `docker build -t leads . && docker run -p 8000:8000 --env-file .env leads`

The app reads environment variables; [.env.example](.env.example) lists them. Without `LLM_API_KEY` it
qualifies with keyword rules. Without `SMTP_HOST` follow-ups are recorded as dry runs and not sent.

## Test

```bash
python -m pytest -q          # workflow and safety behaviour
python evals/run_evals.py    # qualification against 10 labelled enquiries
```

With rules only, the evaluation scores 9/10. The miss: "we could use some marketing support" is read as
a support request (so it would go to a person, not be dropped). These ten cases are small and were
written alongside the rules, so treat the number as a smoke test, not a measure of accuracy.
The model path is covered by tests with a stubbed model.

Design decisions, assumptions and limits: [docs/DESIGN.md](docs/DESIGN.md).

Built with Claude Code as an AI coding assistant.
