# Mini PRD: lead response for a small services business

## Problem
One person reads every enquiry, judges it, copies it into a sheet and decides whom to chase. Replies are
slow, judgement varies, and hot leads go cold.

## Users
- **Sales owner:** wants a short queue of people worth calling, with the reason.
- **Founder:** wants to know nothing is dropped and nothing embarrassing is sent.
- **The lead:** wants a quick, relevant reply and an easy way to stop messages.

## Automated and human
| Automated | Human |
|---|---|
| Capture, de-duplication, extraction, scoring | Calls and meetings, quotes and prices |
| Offering approved meeting times | Sending the invite |
| Clarifying questions, warm follow-ups, parking | Complaints, legal threats, requests for a person |
| Spam closing, opt-out | Low confidence, support, suspected manipulation, no consent |

## Success metrics
| Metric | Target for a first month |
|---|---|
| Speed to first reply | under 1 minute for automated routes |
| Hot-lead capture (hot leads that reach a person the same day) | 95%+ |
| Handover acceptance (handovers the sales owner agrees needed them) | 80%+ |
| Hot leads that book a meeting | measure first, then set |
| Opt-out rate on automated messages | under 3% |

## Scope
In: four intake paths, CRM, scoring, follow-up, handover queue, evaluation.
Out for now: live Instagram and WhatsApp, calendar booking, multiple users, learned scoring.

## Risks
| Risk | Mitigation |
|---|---|
| A hot lead is scored cold | Low confidence and stated budget go to a person; weekly review of parked leads |
| Automation says something untrue | Approved templates; generated text is filtered |
| Prompt injection | Model cannot act; suspicious text goes to a person |
| Too many handovers | Track acceptance; tune the confidence threshold |
| Personal data exposure | Minimal fields, masked logs, opt-out, access token |
