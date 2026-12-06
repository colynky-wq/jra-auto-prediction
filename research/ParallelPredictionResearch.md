# KeibaAI Parallel Prediction Research (read-only)

Status: quality_limited_research_only
Source strict audit: 2026-12-06T16:41:30+09:00
Formal AI / betting unchanged; no automatic candidate promotion.

## Track 1: Collection and verification
- Verified aligned races: 211
- Independently matched races: 206
- Remaining matched races for the 300-R research gate: 94
- Formal capture misses: 65
- Outstanding quality issues: 73
- Pending selected settlements: 3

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
- Immutable T-10 shadow records: 107
- Independently result-matched shadows: 103
- Current evidence status: prospective_descriptive_only
- 100 prospective matched races is only a descriptive review milestone.
| Event | Paired races | Market Brier | 25%-AI Brier | 50%-AI Brier | Existing AI Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| win | 103 | 0.06101237 | 0.06096407 | 0.06092139 | 0.06085293 |
| top2 | 103 | 0.10071743 | 0.10073052 | 0.10077878 | 0.10098079 |
| top3 | 103 | 0.13294851 | 0.13271773 | 0.13265527 | 0.13303529 |

Do not infer profitability or promote a model from these descriptive comparisons.
Audit quality issues remain visible; the 300-R beta gate is separate.
