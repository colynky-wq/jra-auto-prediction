# KeibaAI Parallel Prediction Research (read-only)

Status: quality_limited_research_only
Source strict audit: 2026-12-19T16:20:02+09:00
Formal AI / betting unchanged; no automatic candidate promotion.

## Track 1: Collection and verification
- Verified aligned races: 265
- Independently matched races: 257
- Remaining matched races for the 300-R research gate: 43
- Formal capture misses: 116
- Outstanding quality issues: 125
- Pending selected settlements: 4

## Track 2: Fixed historical probability diagnostics
Scored races (within registered first 200 only): 195
| Cohort | Event | Races | AI Brier | Market Brier | Fixed 50:50 Brier | AI minus market |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| first100 | win | 98 | 0.057347 | 0.057252 | 0.05729 | 5.621e-05 |
| first100 | top2 | 98 | 0.10025 | 0.099737 | 0.099918 | 0.00057063 |
| first100 | top3 | 98 | 0.135205 | 0.13441 | 0.134472 | 0.00105233 |
| confirmation101to200 | win | 97 | 0.058671 | 0.058775 | 0.058712 | -0.00010213 |
| confirmation101to200 | top2 | 97 | 0.097192 | 0.096741 | 0.096898 | 0.00039937 |
| confirmation101to200 | top3 | 97 | 0.128214 | 0.127485 | 0.127528 | 0.00031039 |

Lower Brier is better. A negative AI-minus-market delta favors AI.
These historical scores are not evidence that any new model improves future bets.

## Track 3: Prospectively frozen candidate validation
- Immutable T-10 shadow records: 161
- Independently result-matched shadows: 154
- Current evidence status: prospective_descriptive_only
- 100 prospective matched races is only a descriptive review milestone.
| Event | Paired races | Market Brier | 25%-AI Brier | 50%-AI Brier | Existing AI Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| win | 154 | 0.06247434 | 0.0624291 | 0.06238952 | 0.06232731 |
| top2 | 154 | 0.10306867 | 0.10301689 | 0.10300117 | 0.10307791 |
| top3 | 154 | 0.13645678 | 0.13608321 | 0.13588146 | 0.13599339 |

Do not infer profitability or promote a model from these descriptive comparisons.
Audit quality issues remain visible; the 300-R beta gate is separate.
