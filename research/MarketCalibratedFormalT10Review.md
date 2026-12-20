# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-20T16:15:05+09:00
2024-selected market power: 1.05
Matched formal win races: 287

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 287 | 0.059919712126392265 | 0.060003486622944975 | 0.05999556577826491 | 7.585e-05 | [-0.00013049, 0.00030715] |
| top2 | 287 | 0.10163323158995657 | 0.10143784515508088 | 0.10147715351363319 | -0.00015608 | [-0.00084406, 0.00050257] |
| top3 | 287 | 0.13496858381760377 | 0.13509243766369183 | 0.1353908668684074 | 0.00042228 | [-0.00081826, 0.00165018] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
