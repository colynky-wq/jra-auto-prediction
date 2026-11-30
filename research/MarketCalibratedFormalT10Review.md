# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-11-30T14:52:23+09:00
2024-selected market power: 1.05
Matched formal win races: 153

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 153 | 0.05945729051069845 | 0.05940787366903097 | 0.05939678726140643 | -6.05e-05 | [-0.00034032, 0.00022062] |
| top2 | 153 | 0.09954406708457267 | 0.09894468227879416 | 0.09886367654158161 | -0.00068039 | [-0.0015316, 0.00019047] |
| top3 | 153 | 0.13144246691110156 | 0.12997960549361037 | 0.1300027397688674 | -0.00143973 | [-0.00300336, 0.000179] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
