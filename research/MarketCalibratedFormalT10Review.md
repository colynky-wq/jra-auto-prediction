# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-06T16:41:30+09:00
2024-selected market power: 1.05
Matched formal win races: 206

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 206 | 0.05976121296708709 | 0.05980502701956694 | 0.059749617440226215 | -1.16e-05 | [-0.00025584, 0.00022788] |
| top2 | 206 | 0.1014098032921476 | 0.10094482084954104 | 0.10089217460139407 | -0.00051763 | [-0.00124519, 0.00024178] |
| top3 | 206 | 0.13447177276896968 | 0.13384351159890262 | 0.13399387929491932 | -0.00047789 | [-0.00185897, 0.00091153] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
