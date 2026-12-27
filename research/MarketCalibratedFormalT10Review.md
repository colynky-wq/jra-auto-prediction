# Frozen T10 retrospective benchmark: historical 2024 market calibration

Status: retrospective_same_timestamp_not_prospective_promotion
Source aligned audit: 2026-12-27T16:40:21+09:00
2024-selected market power: 1.05
Matched formal win races: 318

| Event | Races | Existing formal AI | Original T10 market | Calibrated T10 market | Candidate - existing AI | Whole-race CI 95% |
|---|---:|---:|---:|---:|---:|---|
| win | 318 | 0.05955416652996958 | 0.059629323777981996 | 0.05962277278964491 | 6.861e-05 | [-0.00013491, 0.00028012] |
| top2 | 318 | 0.10139921379530187 | 0.10125748727411528 | 0.10131709614039915 | -8.212e-05 | [-0.00071551, 0.00056889] |
| top3 | 318 | 0.13472520376121577 | 0.13504624886455188 | 0.1353718621954652 | 0.00064666 | [-0.00053127, 0.00177526] |

Lower is better. A negative candidate-minus-formal-AI delta favors calibration.
This is a retrospective comparison on originally frozen T10 inputs.
It is NOT a first-frozen prospective test of the new strategy or an ROI claim.
