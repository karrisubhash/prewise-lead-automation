# Architecture and design

## Workflow

```mermaid
flowchart TD
  A[Instagram DM / comment / lead form] --> N
  B[Website form] --> N
  C[Signed webhook, CSV] --> N
  N[Normalise to one schema] -->|invalid| EQ[(Error queue)]
  N --> D{Seen this delivery?}
  D -->|yes| X[Ignore]
  D -->|no| Q[Extraction agent: LLM with JSON schema, one repair round]
  Q -->|timeout or bad output| R[Keyword rules] --> S
  Q --> S[De-duplicate on email, phone, handle]
  S --> T[Score in code]
  T --> U{Route in code}
  U -->|opt-out| O[Opted out]
  U -->|complaint, injection, wants a person, low confidence, support, no consent| H[Human queue + team alert]
  U -->|spam| Z[Closed]
  U -->|hot| K[Offer approved meeting times] -->|picks one| H
  U -->|warm, details missing| M[Ask one or two questions] -->|answers| Q
  U -->|warm, complete| W[Follow-up sequence]
  U -->|cold| P[Park, or ask once if unclear]
  W -->|replies| H
  K & M & W -->|no reply after 3 messages| Z
  K & M & W -->|delivery fails 3 times| H
```

The only "agentic" steps are reading free text (extraction) and, optionally, wording a warm follow-up.
Scoring, routing, status changes and sending are plain code, so they can be tested and cannot be talked
round. A workflow tool such as n8n was not used: de-duplication, idempotency and the status rules are
easier to test in code.

## Status flow

`new → scored → booking_offered | qualifying | follow_up_sent | parked | handed_over`, then
`closed` or `opted_out`. The allowed moves are a table in [`app/status.py`](../app/status.py); any other
move raises an error. `handed_over` can only be closed or opted out, so automation never restarts on a
lead a person owns.

## Data model
`leads` (contact, sources, extracted facts, score, band, confidence, reasons, status, owner, booked slot,
timestamps), `events` (activity history), `audit` (masked input, model output, decision, action, model,
prompt version), `errors` (error queue).

## Reliability
- **Idempotency:** each delivery is keyed by its id, or by a hash of contact and message. A follow-up is
  claimed in the database before it is sent.
- **Model failure:** three attempts with backoff, one repair round for output that does not validate,
  then keyword rules. The failure is put in the error queue.
- **Database failure:** the webhook writes the payload to `dead_letter.jsonl` and returns 503 so the
  sender retries.
- **Delivery failure:** backoff, error queue, and a person after three failures.
- **Limits:** at most 3 automated messages per lead; none after opt-out.

## Guardrails
- The model returns facts only. It has no field for a score, status or recipient.
- Sentences that try to steer the system are removed before extraction, and the lead goes to a person.
- Messages are approved templates. The one generated variant is rejected if it has a link, price,
  percentage, promise or time.
- Meeting times come only from `MEETING_SLOTS`. A person sends the invite once a time is chosen.
- Audit rows and the error queue mask emails and phone numbers. All test data is synthetic.
- Secrets come from environment variables.

## Assumptions
- The business is a small digital services agency.
- A person is identified by email, else by phone or Instagram handle.
- A DM or comment allows a reply on Instagram. Email needs the consent box.
- One or two clarifying questions, taken from a fixed list, so no facts can be invented.
- Follow-ups at 0, 2 and 5 days (`FOLLOWUP_DELAYS_MIN`), then closed.
- Hot leads get an immediate booking message and the team is alerted at the same moment.

## Limits
- No inbound mailbox or live Instagram reader: replies are logged in the dashboard or through the API.
- No calendar integration: the chosen time is recorded and a person creates the Teams or Meet invite.
- Injection filtering is pattern based and can be evaded. The real protection is that the model cannot act.
- A public form lets someone who knows an email add text to that record. Double opt-in would close this.
- SQLite, an in-memory rate limit and one shared admin token suit a single small instance.
