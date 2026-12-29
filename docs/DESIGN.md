# Design

## Assumptions
The assignment document link returned "404 FILE NOT FOUND", so this is built from the brief in the
invitation email: capture leads from at least two sources, qualify, store, score, then follow up or hand
over to a person. Further assumptions:

- The business is a digital growth agency; a good lead wants to buy, has a budget and a timeline.
- A lead is identified by email, or by phone when there is no email.
- Automatic email needs consent. Without it, a person decides how to make contact.
- Hot leads are worth a person's time immediately, so they get no automated email.

## Scoring
| Signal | Points |
|---|---|
| Buying intent / exploring | 35 / 15 |
| Budget mentioned | 20 |
| Timeline: 30 days / 1-3 months / later | 20 / 12 / 4 |
| Business email domain | 10 |
| Company, phone, need described | 5 each |

Hot 70+, warm 40-69, cold below 40. Every lead stores the reasons behind its score.

## Decisions
- **The model extracts, code decides.** The model returns typed facts, validated with Pydantic. It cannot
  set a score, a status or a recipient, which limits what prompt injection can do. It can still be talked
  into wrong facts, so a person handles every hot lead.
- **Failure never loses a lead.** Model errors fall back to rules; email errors retry with backoff and go
  to a person after three failures; the dashboard queue works even if the team alert fails.
- **Drafts are checked.** A model-written first reply with a link, price, percentage or promise is
  replaced by a template.
- **Idempotent intake.** Webhooks carry `external_id`, so a retried delivery changes nothing.
- **No double sends.** A follow-up is claimed in the database before it is sent.
- **Respect for the lead.** Opt-out is permanent; unsubscribing needs a button press, so mail scanners
  cannot trigger it; a reply stops the sequence.
- **SQLite.** Enough for one instance and zero setup. Postgres is the step for more than one.

## Limits
- Replies are logged by hand (or by calling the reply endpoint); there is no inbound mailbox reader.
- The web form is public, so someone who knows a lead's email could add a message or consent to that
  record. Double opt-in would close this.
- The rate limit is per process and in memory.
- One shared admin token, no user accounts.
- On hosts with temporary disks the SQLite file is lost on restart.

## Next steps
Inbound email parsing, CRM sync, double opt-in, and a larger labelled set built from real enquiries.
