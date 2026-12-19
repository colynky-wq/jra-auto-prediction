# Withdrawal / exclusion integrity candidate — 2026-12-19 JST

Base commit: `ad3c2519a4022706a0aada0ac29d3f27d43eb00d`. Separate research branch; no main
merge, model change, source access policy change, schedule or deployment.
The existing registered cohort source hashes and result settlement logic
are unchanged.

## Problem and changes

Earlier retained evidence confirmed four `entrant_changed` quarantines
with explicit post-capture 競走除外, not ordinary losses. No explicit
pre-capture withdrawal was observed in the 82 inspected archived prerace
snapshots; actual live behavior remains unverified.

- The official current-row parser now separates explicit 取消 / 除外
  markers from active entrants before requiring age, weight or jockey
  fields. Shared frame rowspans and explicitly cancelled merged cells are handled and historical performance
  rows are ignored. Missing active fields and duplicate declared numbers
  fail closed. No cancellation is inferred from a missing odds row.
- In the live fetch path, a withdrawal requires same-response official
  identity evidence. If that evidence is unavailable, the race is held;
  there is no extra request for confirmation and no relaxing of access
  refusal gates. The prior-day early stage can therefore be held when
  a withdrawal is present but a same-day official identity cannot be
  confirmed. This is an intentional conservative limitation.
- Active odds alignment ignores only explicitly withdrawn numbers.
  Missing active odds, unexplained extra numbers, duplicates and roster
  mismatches are distinguished; they never become successful captures.
- New `entry_roster` / `entry_odds_reconciliation` append-only journal
  types keep declared, active, and cancelled/excluded numbers, source
  response SHA-256, observed time, identity evidence and diagnostics.
  The existing outbox's path/hash checks preserve each original journal
  version. Prerace snapshot runner data retains withdrawn number/status
  even if its name or age is unavailable (null, no guess). Existing
  first-frozen formal prediction and independent result exclusion rules
  are left intact. The journal preserves observation metadata and a
  source digest, not a duplicated raw HTML page.
- For any missing or uncertain official declaration, hold rather than
  backfill. Pool-specific opening terms remain subject to existing
  frozen validation; no attempt is made to infer refunds or repricing.

## Offline checks performed

13 new tests (including cancellation with missing fields, exclusion,
past-result marker isolation, shared frames, active/odds alignment,
unchanged normal body-weight fields, preserving snapshots, and a real
local Git outbox simulation of failed push/restart). 16 pre-existing
capture-integrity tests and 33 outbox tests passed, total 62. Python
syntax compilation of modified modules passed. All original schedule/
source restrictions, odds freshness limits and formal timing are unchanged.

The test host lacked BeautifulSoup, requests and LightGBM. The synthetic
XML-compatible fixture adapter exercised the actual new current-row and
active-frame functions (not the external live HTML or model dependency).
The real BS4 integration, full repository regression suite and next real
withdrawal during a live event are not verified here. Test with installed
production dependencies and official fixture(s) before any approved
production integration. No additional provider queries were issued.

Reproduction:
```bash
PYTHONPATH=production python production/test_entry_roster_runtime.py -v
PYTHONPATH=production python -m unittest discover -s production -p 'test_capture_integrity_runtime.py'
PYTHONPATH=production python -m unittest discover -s production -p 'test_live_bundle_publisher.py'
```
