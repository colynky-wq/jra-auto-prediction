# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-19T16:15:57+09:00
2024-selected market power: 1.05
Matched formal win races: 257

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 257 | 0.06086133699212245 | 0.060920662871758374 | 0.06092552788470437 | 6.419e-05 | [-0.00016599, 0.00030013] |
| top2 | 257 | 0.10258130687559318 | 0.10230860957537698 | 0.10232400309995233 | -0.0002573 | [-0.00096361, 0.00046423] |
| top3 | 257 | 0.13595926966621505 | 0.1357681319228711 | 0.13602108403353924 | 6.181e-05 | [-0.00130096, 0.00141165] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
