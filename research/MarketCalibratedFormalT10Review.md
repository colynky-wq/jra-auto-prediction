# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-05T23:30:16+09:00
2024-selected market power: 1.05
Matched formal win races: 179

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 179 | 0.05946737486556364 | 0.059443604316051724 | 0.05938783172445147 | -7.954e-05 | [-0.00032211, 0.00016953] |
| top2 | 179 | 0.10035081261354631 | 0.09979995600259331 | 0.09971530324564881 | -0.00063551 | [-0.00142874, 0.00013872] |
| top3 | 179 | 0.13287236071498912 | 0.13191506614710682 | 0.13199606206906697 | -0.0008763 | [-0.00230532, 0.00066598] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
