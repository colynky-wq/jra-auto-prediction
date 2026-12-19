# Data-quality integration candidate — 2026-12-19 JST

Base main revision: `3158806cd42b7b447a9acb224c852347c8ca4453`. This branch combines three
previously reviewed independent research branches: capture quality audit,
cross-pool freshness/ledger audit, and explicit withdrawal handling.
No registered source hash, main prediction model, existing formal T-12..T-8
gate, provider access restriction, production schedule, or automatic
recommendation is changed. Original verified observations remain original.

## New timed research observer

`production/timed_odds_observation.py` implements T30/T20 research-only
claims and original provider response receipts. Each stage/race/pool has
an exclusive claim before any request and an immutable receipt, with
separate scheduled post, claim, request-start and receipt clocks, raw byte
SHA-256, exact original bytes, provider timestamp and quality classification.
Stale, future, wrong day, identity mismatch, timing overflow, no receipt,
and transport failures are not classified as verified data. Missing and
unverified coverage are explicit and no capture is obtained retrospectively.
A read-only coverage report counts waiting, missing, held, fresh timestamp
only, and changed-schedule records separately.

The opt-in hook in the resilient monitor is **off by default**; no existing
workflow sets the flag. It would use the existing bounded provider helper
for at most one request per call, only when both claim and request clocks
are within the new stage, with 15 seconds of margin and the source child
process bounded by 8 seconds. Formal/recovery processing is first and the
observer skips protected windows and near handoff. Explicit denial or an
interrupted claim stops the pilot for that day; no retries or alternate
provider routes. The source URL remains the already used netkeiba endpoint.
The initial opt-in scope is single-pool win for load testing; the data
format supports the eight existing pool types without enabling those
queries. No source requests were made to test this feature. Entire pool
identity and active-roster coverage are intentionally unverified for
these early receipts; no early receipt is eligible for formal validation.
The optional hook remains disabled until a separately approved, tested
deployment. The branch does not change or enable the production workflow.

New outbox path validation recomputes identity, raw bytes hash, timing
and quality, and enforces immutable claims and receipts. A local Git
simulation confirms failed transmission/restart preserves exact contents.

## Local verification

13 cancellation tests + 18 timed observation tests + 10 cross-pool audit
tests + 6 capture audit tests + 16 integrity journal tests + 33 publisher
tests + 5 archive audit tests + 5 capture recovery tests + 9 freshness tests
+ 28 pace recording tests = 143 passed. Python compilation passed.
The local host lacks the full production package set and checkout;
the live recording resume suite could not import build_signal_data in
that partial checkout. Actual BS4 parser and complete live resume
regressions still require the full dependency environment. The new
read-only branch-specific CI workflow installs that environment and
runs offline fixtures only: no live provider requests, no main writes
or timed enablement. A GitHub Action run is not claimed until observed.
