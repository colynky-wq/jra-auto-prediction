# KeibaAI auto research engine v1

Read-only reporting layer, not a predictor or purchase engine. Existing capture,
audit, H1–H4, candidate validation, and production workflows remain unchanged.

- Every run reads two JSON files from one immutable git commit, records SHA-256,
  checks audit status, identity, counts and settlement reconciliation.
- Fixed hypotheses are consumed from the existing daily report, never recomputed
  over incomplete cohorts. Matched-subset summaries are exploratory only.
- Reports include ROI concentration, date/plan breakdown and reference-ticket
  probability calibration. No fitting, ticket ranking, or changes to thresholds.
- Invalid or mismatched inputs fail; no fabricated results or silent fallback.
- Output is an Actions artifact and job summary, not a commit to main.
- CI runs on this research branch and PR. Weekly schedule runs only after merge.
- Existing Space/automation integration may read the published report artifact;
  this PR does not change either task or Space.

Run: python research/auto_engine/auto_research_engine.py --output /tmp/keibaai-unique-output

Future work: register new statistical research separately with frozen data,
evaluation protocol, and an independent holdout; require human review before
activation. No auto-promotion or betting.
