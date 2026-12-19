# Capture integrity v1 — isolated research review

Base: `732a3c93d03b019529fc2e1a98861538e295cb8c` (2026-12-19).

## Scope

- Capture complete observed schedule before filtering, and preserve each observation as a content-addressed, append-only JSON journal.
- Explicitly distinguish flat, obstacle-excluded, and unverified-course rows. Possible numbering gaps are warnings, not proof of missing races.
- Record source request/receipt timing, provider timestamp, coverage count and rejection reason even when freshness validation fails. No odds values or forecast are output by the diagnostic journal, and no record is eligible for formal validation.
- After an explicit mandatory official-source refusal, preserve a refusal receipt and block same-day restarted formal workers before they access the denied source. An optional odds fallback refusal remains scoped to its existing source-specific guard. Do not circumvent access restrictions.
- Freeze the already-produced outbox bytes before and after optional display builders. Preserve the frozen bytes on interruption and unexpected failures; flush data and directory entries when writing.
- Verify journal fingerprints and identity at publication; disallow conflicting immutable bytes.

## Validation

Offline tests executed against the pinned source with local Git fixtures or
mocked upstream dependencies. No live source requests, predictions, workflow
dispatches, or changes to main were performed.

- 15 new tests: `python -m unittest discover -s production -p test_capture_integrity_runtime.py -v`.
- 14 existing outbox regression tests: push/fetch failure, lost reply, concurrent
  update, unsent-race recovery, peer race retention, immutable conflict,
  partial/non-finite JSON, tampered blob, source upload exclusion, persistent
  publication failure, retry, interruption.
- Python compilation of changed modules passed.

Full dependency-backed CI, real upstream availability and next-event
publication are not verified in this isolated environment. The diagnostics do
not turn failed, stale, post-race, or incomplete inputs into valid prediction
records. Recovery of existing outboxes must use the original complete evidence
and existing strict recovery checks; this change does not recover old records.

## Adoption gate

Review this branch against current main. Run the existing full regression suite
and a no-publish dry run with authorized data sources; confirm journal creation,
outbox preservation and strict result matching. Keep formal capture timing,
freshness gates, model weights, selection and stake logic unchanged.
