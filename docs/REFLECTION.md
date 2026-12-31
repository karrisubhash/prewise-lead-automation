# Reflection

**Limitations.** The keyword rules cannot read Hindi script and miss typos and Telugu-English phrasing;
they send some of these to a person, which is safe but not useful. The 40 test leads are synthetic and
were written and labelled with the same AI assistant that wrote the rules, so the scores are optimistic.
Instagram, email delivery and calendar booking are simulated.

**Cost and latency.** The rules cost nothing and take well under a second per lead. A hosted model adds one
call per message (two for a generated follow-up); the measured figures are in the evaluation report when a
model run has been made. The model call happens outside the database lock, so a slow model does not block
other leads.

**Next.** Real inbound email and Instagram, a calendar API for booking, a labelled set built from real
enquiries, a feedback button on each handover ("worth it / not worth it") to retune the weights, traces
with Langfuse, and Postgres with a job queue when there is more than one instance.
