# Capture quality diagnostic — 2026-12-19 JST

Read-only, independent data quality analysis, not a change to the frozen
verification or production protocol. Source main snapshot:
`f1a182eaf94cc0d6786f51070bb25306fad436cf`.

- 125 issue records: 116 formal capture missing, 8 schedule integrity
  notices (58 late observations, not 58 distinct races), 1 settlement
  integrity issue. Seven result exclusions are counted separately.
- 70/116 missing records have at least one stale provider-odds attempt
  in the independent pace recording projection. This does not establish
  an exclusive root cause. The other 46 have no such evidence in this
  projection. Seven of the 116 have pace-only 'saved' status, three
  'held', and 106 'missing'; those are not formal capture statuses.
- Actual settlement exclusion: 2026-12-13, 202609050401. Frozen start
  10:00, independent result start 10:01. The frozen race key includes
  start time. The explicitly marked nonfinisher is not the direct
  cause of the key mismatch. Keep original records and quarantine;
  provenance for actual rescheduling must be obtained before a separately
  registered reconciliation policy can be considered.
- Listed all 617 retained artifacts (7 pages), of which 11 had live-outbox
  names. Audited nine relevant ZIPs for Dec 6, 12, 19, using original
  manifest dates (one was created Dec 5 UTC but is Dec 6 JST).
  52 missing formal races on these dates, zero overlapping same-archive
  complete sets, zero pending files or bad blobs. This cannot certify
  absent artifacts or rule out other historical copies. 64 missing
  races on other dates have no retained matching live outbox audited
  here, of which 24 precede the existing approved recovery start.
- 265 recorded, 257 matched; formal evidence count unchanged.
- No reconstruction from results, no change to source freshness
  restrictions, no deployment, no automatic recovery or main change.

## Reproduce

From a checkout of the pinned main commit, with the script from this
research branch and the referenced archive reports available:

```bash
python research/audit_capture_quality.py --root . \
  --source-commit f1a182eaf94cc0d6786f51070bb25306fad436cf \
  --archive-audit research/CaptureQuality20261206ArchiveAudit.json \
    research/CaptureQuality20261212ArchiveAudit.json \
    research/CaptureIntegrity20261219Audit.json
python -m unittest discover -s research -p 'test_audit_capture_quality.py' -v
```

Current output was produced from the exact fields used by the script
extracted from the pinned projections and source result records. The
two projections have different generated-at timestamps, retained in
the output. Six offline tests passed. The next live event remains
the required real-world verification of the prior storage changes.
