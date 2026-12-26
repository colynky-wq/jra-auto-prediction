# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-26T11:45:48+09:00
2024-selected market power: 1.05
Matched formal win races: 296

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 296 | 0.05943421663205497 | 0.05952777361114258 | 0.059513907233068174 | 7.969e-05 | [-0.00012975, 0.00030119] |
| top2 | 296 | 0.10093016708471275 | 0.10074798342017031 | 0.10078301408865398 | -0.00014715 | [-0.00082401, 0.00048928] |
| top3 | 296 | 0.1339412889074807 | 0.13405981900726047 | 0.1343446769111046 | 0.00040339 | [-0.00081122, 0.00165937] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
