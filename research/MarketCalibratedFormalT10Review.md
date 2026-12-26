# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-26T11:39:45+09:00
2024-selected market power: 1.05
Matched formal win races: 289

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 289 | 0.059898053269154636 | 0.05998286907284386 | 0.059977917258980336 | 7.986e-05 | [-0.0001234, 0.00030627] |
| top2 | 289 | 0.1016981394137285 | 0.10153146220879428 | 0.10158012005443358 | -0.00011802 | [-0.00078055, 0.00056509] |
| top3 | 289 | 0.13507895414537507 | 0.1352814169629627 | 0.13559436581392603 | 0.00051541 | [-0.00074312, 0.00174494] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
