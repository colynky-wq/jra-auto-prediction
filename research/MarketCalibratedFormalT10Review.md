# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-27T16:14:56+09:00
2024-selected market power: 1.05
Matched formal win races: 317

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 317 | 0.05952860916052549 | 0.05960230714045196 | 0.05959363868803268 | 6.503e-05 | [-0.00014058, 0.00027418] |
| top2 | 317 | 0.10139811235191165 | 0.10124693173036249 | 0.10130505409978886 | -9.306e-05 | [-0.00074433, 0.00054612] |
| top3 | 317 | 0.1346644339908844 | 0.1349559747626853 | 0.13527598209480077 | 0.00061155 | [-0.00049283, 0.00174313] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
