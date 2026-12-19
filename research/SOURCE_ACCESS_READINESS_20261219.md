# Source access readiness and retry-log sensitivity — 2026-12-19 JST

Read-only research follow-up to `36de57a58563ffaaa2781eefaafccbea572c50df`.
Actual access-health source snapshot `9f0439b90996636065e244ae047447e537383454`.
The requester confirmed no Windows PC. No paid signup, cloud provisioning,
access attempt, provider identity change, production setting, main,
formal protocol, recommendation, or model change.

## Official source documentation reviewed

- JRA-VAN Data Lab. product and runtime:
  https://jra-van.jp/dlb/ (Windows 10/11, Japanese, JV-Link, fee listed).
- Data types and publication schedule:
  https://jra-van.jp/dlb/ddata.html (interim odds, race-day changes,
  cancellations, time-series odds; schedule is not a freshness guarantee).
- Official staff response 2026-12-16:
  https://developer.jra-van.jp/t/topic/1607 (no Windows-independent
  official personal API or bulk-data delivery; no individual off-spec
  collection permission, no general frequency threshold).
- Staff response on private cloud 2026-11-25:
  https://developer.jra-van.jp/t/topic/1463 (owner-only personal Windows
  cloud operation is described as possible, but not supported/tested;
  access and encryption safeguards, avoid undue service load).
  Server location and exact proposed configuration remain unverified;
  https://developer.jra-van.jp/t/topic/1608 contained an unanswered
  server-location question on the review date. Do not assume approval.
- Staff explanation of local retention and contract termination:
  https://developer.jra-van.jp/t/topic/1582 (personal data use within
  terms, delete provider data/copies/backups/caches and source-containing
  datasets after trial ends without contract or after cancellation).
- netkeiba policy:
  https://support.keiba.netkeiba.com/hc/ja/articles/39720493823129
  (excessive/obstructive automated access can be restricted; no assurance
  of restoration). No authorized new feed was discovered.

This is a documentation summary, not individualized legal approval.
Check current terms and authorized environments before acquiring any
provider data. Do not upload raw JV-Data to the research GitHub repo.
No new source data has been acquired. Windows cloud is only a conditional
future option, not an approved deployment and not a fix for the 403.

## Current decision

JRA pre-race website: hold observed refusal. Alternative source: hold
stale evidence and unverified automation permission. Local Data Lab.:
no Windows PC. Private Windows cloud: not approved or provisioned.
No other verified source exists in supplied evidence. No route is marked
restored; a positive operator declaration never makes a real data capture
eligible. The readiness module is read-only and explicitly cannot
authorize or schedule a source request.

## Existing stale retry log sensitivity

From original retained selected job log extracts, 1,342 stale retry
log events across 34 races. Counterfactual per-race spacing applied to
already observed event timestamps, including across job handoffs:

| Illustrative spacing | Retained log events | Omitted log events |
|---:|---:|---:|
| 30 seconds | 461 | 881 |
| 60 seconds | 238 | 1104 |
| 120 seconds | 136 | 1206 |

These are illustrative replay counts only, not measured network traffic,
provider-approved request frequency, a deployed policy, or estimated
future capture success. No new source requests; no freshness/window
relaxation. The trade-off cannot be evaluated without separately
authorized actual fresh evidence. No claim these intervals are acceptable
to any provider.

## Verification

10 new readiness/log-sensitivity tests + 11 access health + 10 timed
pair durability + 15 receipt audit + 8 schedule preflight = 54 local
offline tests passed. Actual stored log extracts exactly reconcile 1,342
events, 34 races, and scenario totals.

```sh
PYTHONPATH=research python research/source_access_readiness.py \
 --audit research/JRAAccessHealth20261219.json \
 --jobs-base64-gzip research/fixtures/jra_access_health_20261219_job_lines.json.gz.b64 \
 --windows-pc no --out /tmp/SourceAccessReadiness20261219.json
PYTHONPATH=production:research python -m unittest -v test_source_access_readiness test_jra_access_health test_timed_publication_pair test_timed_receipt_audit test_timed_schedule_preflight
```

Next: only if there is a confirmed authorized data source and supported
or individually verified private environment, validate original source
data locally with provider-approved tools. Keep all original pre-race
evidence unchanged and do not reconstruct missing captures. Continue
offline integrity research without paying for or enabling a new service.
