# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-11-30T16:19:56+09:00
2024-selected market power: 1.05
Matched formal win races: 156

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 156 | 0.05913611310047846 | 0.05907995860157897 | 0.05905635695377924 | -7.976e-05 | [-0.00035828, 0.00019328] |
| top2 | 156 | 0.09903815043137221 | 0.0984130104905125 | 0.09831610149801263 | -0.00072205 | [-0.00157098, 0.00015845] |
| top3 | 156 | 0.13095988017750843 | 0.12953658874313584 | 0.1295510056564297 | -0.00140887 | [-0.00293553, 0.0002083] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
