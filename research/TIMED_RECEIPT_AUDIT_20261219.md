# Timed observation receipt audit — 2026-12-19 JST

Follow-up to research schedule preflight commit
`f8c8ab5f506b3d30855e1e1e2dfe6b54fc769f63`. This is a standalone,
read-only research audit, not a new live collector, provider request,
model, recommendation, formal capture rule, or workflow change.

## What is audited

The audit combines an original first-observed schedule (verified Git blob
hash) and supplied immutable claim/receipt files. It separates:

- Planned opportunity: late schedule, complete protected-window overlap,
  or theoretical unprotected opportunity under the first roster.
- Missing evidence: disabled pilot, unknown pilot state, not yet due,
  absence consistent with the planning constraint, absence consistent
  with previously observed stop evidence, or unexplained absence **in
  the supplied snapshot**.
- Evidence: orphan receipt, incomplete claim, invalid record, mismatched
  claim/receipt, schedule mismatch, future records relative to as-of time,
  first-schedule consistency holds, structurally valid receipt.
- Transport result, source timestamp freshness, reported identity and
  unverified roster coverage are independent fields.
- Extra unregistered paths, evidence despite a caller-declared disabled
  pilot, and earlier refusal/claim-without-receipt signals are reported.

A refusal or incomplete claim is consistent with the existing pilot's
stop rule but the audit does not claim that a historical worker saw it.
Timing conflict is based on the first schedule, not proof of a live
violation after a rescheduling. No historical missing odds are inferred.

## Negative control (synthetic, not live acquisition)

Seven real historical schedule fixtures, 221 races, 442 win-pool stages,
with an intentionally empty temporary directory representing an evidence
snapshot. The independent audit exactly reconciles every expected slot:

| Caller-provided pilot state | Dispositions |
|---|---|
| disabled | 442 not expected (zero unexplained failure alerts) |
| unknown | 442 unknown (zero unjustified failure claims) |
| enabled | 264 planning-constraint consistent, 178 unexplained in snapshot |

Planning independent of pilot state: 58 first schedule observed too late,
206 fully protected, 178 theoretical opportunity under the first schedule.
This is a constructed negative control; no live receipt or provider
success has been measured. The feature has not been enabled. Main and
production configuration remain unchanged.

## Verification and reproduction

15 new offline tests, 8 schedule preflight regressions, 18 original timed
observation regressions, 16 capture / cross-pool quality regressions:
57 passed locally. No source requests were made; synthetic fetches only.
The prior GitHub Actions 172-test run tested the integrated candidate,
not this subsequent audit.

```sh
PYTHONPATH=production:research python -m unittest discover -s research -p 'test_timed_receipt_audit.py' -v
PYTHONPATH=production:research python -m unittest discover -s research -p 'test_timed_schedule_preflight.py' -v
PYTHONPATH=production:research python -m unittest discover -s production -p 'test_timed_odds_observation.py' -v
PYTHONPATH=production:research python -m unittest discover -s research -p 'test_*quality.py' -v
```

For a pinned, complete read-only copy of a report tree, provide its exact
retained schedule blob and evidence snapshot identity; default to unknown
pilot state unless explicitly documented. An output file is required.

```sh
python research/timed_receipt_audit.py --root . \
 --fixtures research/fixtures/timed_schedule_replay_20261219.json \
 --day 20261219 --as-of 2026-12-19T23:59:00+09:00 \
 --pilot-state unknown --snapshot-label '<pinned snapshot identifier>' \
 --out /tmp/timed-receipt-audit.json
```

Next live verification still requires approval to enable a separately
reviewed, load-bounded collection arrangement. Do not weaken formal or
recovery protection to increase an unverified early-data count. On a
future approved pilot, first verify access authorization, actual provider
response, source timestamp, durable claim/receipt and exact outbox
publication before treating data as research evidence; only then consider
whether any independent collection worker would be warranted.
