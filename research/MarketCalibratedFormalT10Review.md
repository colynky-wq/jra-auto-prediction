# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-06T14:34:48+09:00
2024-selected market power: 1.05
Matched formal win races: 196

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 196 | 0.060194746576236434 | 0.06020908112997469 | 0.06016064740587962 | -3.41e-05 | [-0.00028706, 0.00020663] |
| top2 | 196 | 0.10176164085460898 | 0.10121731100213142 | 0.10115393270433236 | -0.00060771 | [-0.00135709, 0.00021408] |
| top3 | 196 | 0.1346189575912919 | 0.13384845582272337 | 0.13398073724283385 | -0.00063822 | [-0.00205776, 0.000875] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
