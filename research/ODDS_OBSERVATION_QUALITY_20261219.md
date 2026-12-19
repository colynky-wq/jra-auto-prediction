# Independent odds observation quality audit — 2026-12-19 JST

Research only. Base main revision: `ce14c8ed0896e45b6922dd03e2a2f18520f9ff63`.
The existing production freshness diagnostic already reported provider age;
the new layer adds receipt/record-clock checks, actual time-window tagging,
all-eight-pool counts, conflict isolation and an optional append-only receipt
ledger. It never changes the registered or production data, and does not
collect new odds, publish projections, or enable anything automatically.

Eleven original live outbox ZIPs from Dec 6, 12, 13, 19 were verified using
the existing bounded archive checker. Across 81 races on Dec 6, 12, 13,
648 unique pool paths were present. Of these netkeiba pool records,
642 had ready values but the provider-reported origin time was over
30 minutes old at receipt; six were unavailable. All 648 were recorded
within T-12..T-8; zero complete eight-pool sets pass the new separate
timestamp quality check. No complete formal pool records were observed
in the four Dec 19 archives. This is not a census of all dates or a
claim that formal AI prediction records are all unusable: all 81 embedded
primary win prediction freshness labels report JRA verified at receipt
and at publication. Those labels are not an independent upstream audit.
The older cross-pool records must not be deleted or retroactively rewritten.

The ledger stores exact original bytes and a SHA-256 bound metadata envelope
per race/pool/actual stage and content digest. Real receipt and record
timestamps, not job names, determine stage. Research-only windows T30, T20,
T10 use +/-2 minutes; existing capture gates remain unaffected. Source
timestamps over 30 minutes old, future, missing, wrong-day, unavailable
or invalid clocks never count as a quality pass. No odds values are
fabricated after a race. Actual T30/T20 source acquisition and scheduling
are NOT enabled by this branch; the ledger is an offline tested component.

Ten offline tests passed. In a separate scratch ledger, all 648 original
records were replayed twice with identical content hashes and no overwrite.
The original ZIPs are retained by GitHub Actions; no duplicative raw odds
ledger is published to the branch. A new live integration and separate
approval would be required for any change to production workflows.

Reproduce with original ZIPs from the recorded artifact IDs (see JSON):
```bash
PYTHONPATH=production python research/odds_observation_quality.py \
  --source-commit ce14c8ed0896e45b6922dd03e2a2f18520f9ff63 /path/to/original/*.zip
PYTHONPATH=production:research python -m unittest discover -s research \
  -p 'test_odds_observation_quality.py' -v
```

## Withdrawal and exclusion check

All four frozen aligned `entrant_changed` exclusions (Nov 14, 22, 30,
Dec 13) were compared with the saved independent results. Each had one
explicit 競走除外 (result status 除外); roster numbers/names otherwise matched.
Those are deliberate quarantines, not ordinary errors or losses. The
archived pre-race snapshots inspected (82 unique) had zero explicit
withdrawals, so pre-capture live cancellation behavior is NOT established.
The production HTML parser lacks an explicit cancellation marker check;
the active-odds join assumes its input is the active roster. Optional
entry evidence preserves withdrawal flags but does not explicitly filter
the model input. A retained withdrawn row may therefore trigger a mismatch.
A targeted parser/active-roster regression fixture and approved integration
are still required; no change to frozen protocols or parser was made.
