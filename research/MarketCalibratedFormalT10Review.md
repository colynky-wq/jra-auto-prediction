# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-05T14:46:29+09:00
2024-selected market power: 1.05
Matched formal win races: 170

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 170 | 0.05974256264638746 | 0.059682698132939485 | 0.05962973113476436 | -0.00011283 | [-0.00037041, 0.00014017] |
| top2 | 170 | 0.1004340341344539 | 0.09979057808447811 | 0.09968372894227048 | -0.00075031 | [-0.00157981, 9.661e-05] |
| top3 | 170 | 0.13258219035979343 | 0.1313532758838029 | 0.1313882317735814 | -0.00119396 | [-0.00259886, 0.00032413] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
