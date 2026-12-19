# Distinguish source time from acquisition time — 2026-12-19 JST

Research-only read-only follow-up to `eb305da08f18e87581bf30364955515fb5799b6d`.
No source request, prediction, purchase, model, main, formal gate or
production schedule change. Reuses the verified original scratch ledger
described in ODDS_OBSERVATION_QUALITY_20261219.md (archives Dec 6, 12, 13).

The 648 original records were revalidated from bytes/hash and derived
metadata. 642 have usable reported clocks, six unavailable.
All 648 were actually obtained at T10 (record windows +/-2 minutes).
Among 81 distinct win-pool race records:
- actual receipt median 11.48 minutes before scheduled post;
- reported source time median 64.12 minutes before scheduled post,
  range 61.33 to 65.68;
- reported receipt age median 52.58 minutes.
All 81 races share one reported source timestamp among available pool
records within that race. This is an observed timestamp label, not
independent proof of the data provider's true refresh time.

An observation received at T10 with a reported T64 source clock is NOT
a record collected or available at T64, T30, or T20. Never backdate it or
retroactively promote it. The user wants enough time before post: a
separate research comparison with originally frozen T30/T20 observations
and T10 controls is appropriate only once a permitted and verified
source exists. Use independent date-based evaluation, matched races,
coverage, probability calibration and proper scoring rules; distinguish
the actual observation clock from source age and report missingness.
No evidence that earlier data is predictively adequate has been generated
by this clock audit. In particular, the old records are not invalidated
as historical diagnostics, nor made formal evidence.

7 targeted clock audit tests, 10 original archive-quality regression
tests and 8 schedule replay tests pass locally (25 tests).
Reproduce after creating the original verified scratch ledger:
```sh
PYTHONPATH=production:research python research/odds_timing_provenance.py \
 --ledger /path/to/verified-ledger --out /tmp/OddsTimingProvenance20261219.json
PYTHONPATH=production:research python -m unittest -v test_odds_timing_provenance test_odds_observation_quality test_timed_schedule_preflight
```
