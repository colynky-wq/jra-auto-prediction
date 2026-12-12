# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-12T21:00:01+09:00
2024-selected market power: 1.05
Matched formal win races: 224

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 224 | 0.06016120567142518 | 0.06020630340369872 | 0.06017426567636334 | 1.306e-05 | [-0.00022754, 0.00024891] |
| top2 | 224 | 0.10172666423273621 | 0.10137203337474032 | 0.10134810933710854 | -0.00037855 | [-0.00112781, 0.00033344] |
| top3 | 224 | 0.13497835851190837 | 0.13449103263140658 | 0.1346814160319443 | -0.00029694 | [-0.00161584, 0.00102367] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
