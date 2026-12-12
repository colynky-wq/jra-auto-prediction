# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-12T20:06:29+09:00
2024-selected market power: 1.05
Matched formal win races: 207

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 207 | 0.05981420054643864 | 0.059858521157947216 | 0.05980748667788058 | -6.71e-06 | [-0.000251, 0.00023547] |
| top2 | 207 | 0.10133436640212343 | 0.10086717457701048 | 0.10081457396207161 | -0.00051979 | [-0.0012655, 0.00024306] |
| top3 | 207 | 0.13457632522053437 | 0.13397214891284856 | 0.1341303000093052 | -0.00044603 | [-0.00184264, 0.00091245] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
