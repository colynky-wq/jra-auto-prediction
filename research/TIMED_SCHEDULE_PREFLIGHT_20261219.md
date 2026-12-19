# Timed odds observation — schedule feasibility research, 2026-12-19 JST

Research-only follow-up to integrated candidate
`753a265e903ec36a3b94291d01447d2f2b005d83`; source schedule blobs read from
main revision `3158806cd42b7b447a9acb224c852347c8ca4453`.
No main, formal capture, provider, prediction, recommendation, or workflow
setting changes. No requests to data providers; no retrospective odds.

## Finding

Seven retained first-observed flat-race schedules (Nov 28–29, Dec 5–6,
12–13 and 19) contain 221 races / 442 additional observation stages.
Original source bytes and Git blob identities are preserved in the fixture.

With an uninterrupted hypothetical worker at 10-second polls, beginning
no earlier than the schedule's original observation timestamp, the existing
candidate's global formal/recovery protection gives:

| Stage | Expected | Opportunity selected | Entire available window protected | Schedule not yet observed |
|---|---:|---:|---:|---:|
| T30 | 221 | 93 | 98 | 30 |
| T20 | 221 | 85 | 108 | 28 |
| Total | 442 | 178 | 206 | 58 |

178 / 442 = 40.27% hypothetical opportunity, not a measured acquisition
rate. Even with the first schedule available before the first window,
197 / 442 opportunities (44.57%) and 245 entire windows protected.
Protection is established by continuous closed-interval union, not merely
a sampled lack of polls. The result does not establish the historical
runner's actual uptime, request latency, freshness, provider access, or
complete active roster. Actual acquisition may be lower; changed/absent
schedules are not included. No claim that tomorrow has the same roster
or opportunity count. The existing candidate remains disabled.

## Next-stage decision

Do not enable the integrated candidate expecting full T30/T20 coverage.
As an initial pilot, use the preflight to disclose structural opportunity
and separately classify windows protected by the formal pipeline,
schedule not yet observed, transport failures, invalid/stale receipts,
and unexplained missing. Keep formal/recovery protection and provider
access rules unchanged; never fetch after the target window or fabricate
historical evidence. A separate execution arrangement, load budget,
and access authorization must be reviewed before any expanded collection.
The exact day roster and real request outcomes remain live-only checks.
The available schedule simulation does not authorize a production change.

## Reproducibility

```sh
python research/timed_schedule_preflight.py \
  --fixtures research/fixtures/timed_schedule_replay_20261219.json \
  --out research/TimedSchedulePreflight20261219.json
python -m unittest discover -s research -p 'test_timed_schedule_preflight.py' -v
```

The 8 new offline tests pass locally, including an equivalence check
against the actual collector with only synthetic fetch bytes, closed
guard endpoints, late schedule, original blob SHA and full reconciliation.
The prior integration's 172 CI tests passed (run 50484724243); they are
not claimed as a rerun for this new research-only commit.
