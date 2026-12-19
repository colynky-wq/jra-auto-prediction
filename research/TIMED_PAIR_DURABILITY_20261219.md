# Timed observation publication durability — 2026-12-19 JST

Research-only follow-up to `40e132328894c56d91692cfe9d416ca77cf40785`.
The timed collector is still disabled by default. This change affects only
pending timed claim/receipt paths in the candidate publisher; it adds no
source requests, odds, formal eligibility, model, purchase settings,
production schedule or main changes.

## Confirmed defects in the prior candidate

Five tests against the exact preceding publisher reproduced failure:
a conflicting remote claim with a later unrelated receipt; an orphan
local receipt; two individually valid but mismatched local records; a
corrupt receipt blob with partial publication of its claim; and
replacement of previously frozen unsent bytes by modified local files.
These are deliberately injected **offline** faults, not evidence of actual
historical live incidents or the state of the current main.

## Correction

- Before staging, group timed paths by race/stage/pool. Validate the
  observed/pending digest, frozen blob SHA-256, complete record envelope
  and the corresponding claim in the same pinned remote tree.
- Keep a valid claim-only publication as an explicit incomplete stop marker.
  Never publish a receipt lacking its exact claim. Hold all pending files
  in a conflicting or corrupt group; leave existing remote bytes untouched.
- Do not silently repair an existing orphan/mismatched remote pair.
- Stage the same checksum-verified bytes from memory rather than rereading
  individual blobs after group validation. The entire Git update is subject
  to normal non-fast-forward rejection, and retried against a new base.
- Protect the initial frozen timed bytes from replacement in a later
  capture pass. Report local mutation as a capture error.
- Other valid timed groups and unrelated files can still publish. On a
  repeated successful push when the reply was lost, no duplicate commit.

## Verification

10 new local Git regression scenarios passed; 100 tests passed in the
combined run (33 publisher + 18 timed collector + 10 new durability +
15 receipt audit + 8 preflight + 6 capture audit + 10 pool quality).
The five pre-fix reproducers failed as expected against the original file
from the pinned base, then passed on this candidate.

```sh
PYTHONPATH=production:research python -m unittest -v test_live_bundle_publisher test_timed_odds_observation test_timed_publication_pair test_timed_receipt_audit test_timed_schedule_preflight test_audit_capture_quality test_odds_observation_quality
```

New branch-scoped CI has read-only contents permission, no schedule,
no production write, and runs local temporary Git repositories only.
A CI result is only established when actually observed.

## Remaining limit

Local fsync does not prove survival if a runner disappears before the
outbox snapshot is published or an artifact is retained. An incomplete
claim may need to remain held; never repeat the uncertain source request,
invent missing original response bytes, or combine different runs.
After a valid claim has been published, a restarted publisher may only
complete its matching original receipt, not fetch a replacement.
Formal-bundle recovery tooling is not changed to recover this new type.
Cross-runner/final artifact availability and an actual scheduled pilot
remain unverified. No permission to deploy or enable the collector is
implied by these tests.
