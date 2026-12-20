# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-20T16:19:26+09:00
2024-selected market power: 1.05
Matched formal win races: 288

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 288 | 0.05989839493503905 | 0.059983611158359124 | 0.05997712275008168 | 7.873e-05 | [-0.0001307, 0.00030696] |
| top2 | 288 | 0.1016224164305007 | 0.10144470646557635 | 0.10148789402792763 | -0.00013452 | [-0.00078703, 0.00052599] |
| top3 | 288 | 0.13497653570996165 | 0.13513914952265277 | 0.1354433463765008 | 0.00046681 | [-0.00078548, 0.0017266] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
