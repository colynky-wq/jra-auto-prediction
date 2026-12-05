# KeibaAI Parallel Prediction Research (read-only)

Status: quality_limited_research_only
Source strict audit: 2026-12-05T23:30:16+09:00
Formal AI / betting unchanged; no automatic candidate promotion.

## Track 1: Collection and verification
- Verified aligned races: 184
- Independently matched races: 179
- Remaining matched races for the 300-R research gate: 121
- Formal capture misses: 64
- Outstanding quality issues: 71
- Pending selected settlements: 3

## Track 2: Fixed historical probability diagnostics
Scored races (within registered first 200 only): 179
| Cohort | Event | Races | AI Brier | Market Brier | Fixed 50:50 Brier | AI minus market |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| first100 | win | 98 | 0.057347 | 0.057252 | 0.05729 | 5.621e-05 |
| first100 | top2 | 98 | 0.10025 | 0.099737 | 0.099918 | 0.00057063 |
| first100 | top3 | 98 | 0.135205 | 0.13441 | 0.134472 | 0.00105233 |
| confirmation101to200 | win | 81 | 0.057381 | 0.057408 | 0.057384 | -1.548e-05 |
| confirmation101to200 | top2 | 81 | 0.094356 | 0.093795 | 0.094008 | 0.00052694 |
| confirmation101to200 | top3 | 81 | 0.124566 | 0.123256 | 0.123595 | 0.00084231 |

Lower Brier is better. A negative AI-minus-market delta favors AI.
These historical scores are not evidence that any new model improves future bets.

## Track 3: Prospectively frozen candidate validation
- Immutable T-10 shadow records: 80
- Independently result-matched shadows: 76
- Current evidence status: insufficient_prospective_evidence
- 100 prospective matched races is only a descriptive review milestone.
| Event | Paired races | Market Brier | 25%-AI Brier | 50%-AI Brier | Existing AI Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| win | 76 | 0.06059005 | 0.06057224 | 0.06055942 | 0.06054871 |
| top2 | 76 | 0.09794018 | 0.09798754 | 0.09806899 | 0.09833418 |
| top3 | 76 | 0.12808856 | 0.12801398 | 0.12810069 | 0.12875792 |

Do not infer profitability or promote a model from these descriptive comparisons.
Audit quality issues remain visible; the 300-R beta gate is separate.
