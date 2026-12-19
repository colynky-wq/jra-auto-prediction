# Source-specific access health audit — 2026-12-19 JST

Read-only research. Pinned main commit
`9f0439b90996636065e244ae047447e537383454`. Code branch based on the
offline timed-pair durability candidate `64be9f7d214d32596dee94329c3ae7a3920efe26`.
No source request, access circumvention, retry, main change, live schedule
change, missing-data reconstruction, model or recommendation change.

## Confirmed findings

- Actual live job 155540923505 (run 50412097379) logged
  `jra_navigation_access_restricted_http_403` at 09:33:02 JST, then
  `JRA_ACCESS_RESTRICTED_STOP`. The same refusal is recorded in the
  pinned `reports/20261219/JRAWinOddsFallbackAccessRestricted.json`.
  The fallback and stop log messages describe the same incident; do not
  count this as two independent HTTP requests. Mandatory official entry/
  navigation refusal remains unresolved; no additional probe was made.
- Selected subsequent monitor jobs 155563978304 and 155609293005 logged
  1,342 stale win-odds retry events (769 formal, 573 late recovery)
  across 34 distinct races. These are monitor log events, not network
  request counts. The first job's stale exception is not a retry line.
  The latter job recorded one LATE_RECOVERY success. No formal success
  line in the five inspected jobs. The 19:40 job did not show a worker
  launch; success of a workflow status alone is not evidence of capture.
- The retained schedule contains 35 flat races. The pace projection
  (19:49:19 JST) has 34 missing and one saved research record. The
  formal aligned projection (16:20:02 JST) identifies all 35 as missing.
  Separate result projection contains 36 results including one obstacle
  race, all labelled independent_schedule_jra_result; 22 have official
  race-level lap validation. Result-side access does not prove entry or
  interim odds availability or access restoration.
- Actual main's `jra_refusal_recorded` was inspected at that revision and
  evaluated with the authentic saved refusal marker in a temporary
  directory: 5 checks passed (no marker, mandatory refusal, separate day,
  optional odds-only refusal, corrupt marker). It is a conservative
  stop guard, not an access-restoration mechanism.

## Audit design

`jra_access_health.py` independently reports refusal evidence, stale
retry event counts, capture status, result-side status, missing
jobs/evidence limitations and scope. No "healthy" status can be inferred
from missing refusal logs or successful results. Scope is selected
retained jobs and pinned projections, not an exhaustive provider audit.
The fixture retains the selected allowlisted log lines only, compressed as
base64 text, and a normalized report extract. It excludes raw HTTP
responses, secrets, and unrelated job log contents. Blob SHA values of
original source files and SHA-256 of the exact normalized inputs are
recorded in the output.

## Reproduce

```sh
python - <<'PY'
from pathlib import Path
import base64,gzip
f=Path('research/fixtures/jra_access_health_20261219_job_lines.json.gz.b64')
Path('/tmp/jra_access_job_lines.json').write_bytes(gzip.decompress(base64.b64decode(f.read_text().strip(),validate=True)))
PY
python research/jra_access_health.py \
  --sources research/fixtures/jra_access_health_20261219_sources.json \
  --jobs /tmp/jra_access_job_lines.json \
  --out /tmp/JRAAccessHealth20261219.json
PYTHONPATH=production:research python -m unittest -v test_jra_access_health test_timed_publication_pair test_timed_receipt_audit test_timed_schedule_preflight
```

44 local offline tests passed: 11 new access-audit tests (including exact
fixture reconciliation), 10 pair-durability, 15 receipt-audit and 8
preflight regressions. Five direct checks of the pinned actual-main
refusal guard passed separately. No live provider access tested.

## Next action

Do not repeatedly probe refused endpoints, change access identity, route
around the denial or relax the source freshness gate. Confirm an
authorized data source/permission for the intended collection first.
Keep stop signals, actual timestamps, and source/endpoint-specific
coverage separate. For any authorized future run, only independently
verified fresh original records confirm that the pre-race path works;
results-only successes remain separate. Main and production are unchanged.
