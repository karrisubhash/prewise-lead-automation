# Prompt pack

| File | Version | Used for |
|---|---|---|
| [extract_v1.txt](../app/prompts/extract_v1.txt) | v1 | Extraction: the schema and nothing else (baseline) |
| [extract_v2.txt](../app/prompts/extract_v2.txt) | v2 (default) | Extraction with definitions for each field, multilingual note |
| [draft_v1.txt](../app/prompts/draft_v1.txt) | v1 | Optional wording of the first warm follow-up |

`PROMPT_VERSION` picks the extraction prompt, and every audit row records it.

## Schema
`{schema}` in the prompts is filled from the Pydantic model in [`app/qualify.py`](../app/qualify.py), so the
prompt and the validation cannot drift apart: intent, timeline, budget, decision_maker, company, location,
need_summary, wants_human, complaint, spam, opt_out, confidence.

## Design notes
- The enquiry is wrapped in `<enquiry>` tags and described as data.
- There is deliberately no score or action field.
- Budget must be copied from the text, never estimated.
- Contact details are read by regular expression, not by the model.
- Invalid output is sent back once with the validation error (repair).
- Opt-out and complaint are also checked by code, so a model miss cannot skip them.
