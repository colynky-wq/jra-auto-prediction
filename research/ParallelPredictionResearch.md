# KeibaAI Parallel Prediction Research (read-only)

Status: quality_limited_research_only
Source strict audit: 2026-11-30T16:19:56+09:00
Formal AI / betting unchanged; no automatic candidate promotion.

## Track 1: Collection and verification
- Verified aligned races: 161
- Independently matched races: 156
- Remaining matched races for the 300-R research gate: 144
- Formal capture misses: 63
- Outstanding quality issues: 69
- Pending selected settlements: 3

## Track 2: Fixed historical probability diagnostics
Scored races (within registered first 200 only): 156
| Cohort | Event | Races | AI Brier | Market Brier | Fixed 50:50 Brier | AI minus market |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| first100 | win | 98 | 0.057347 | 0.057252 | 0.05729 | 5.621e-05 |
| first100 | top2 | 98 | 0.10025 | 0.099737 | 0.099918 | 0.00057063 |
| first100 | top3 | 98 | 0.135205 | 0.13441 | 0.134472 | 0.00105233 |
| confirmation101to200 | win | 58 | 0.057187 | 0.057147 | 0.057157 | 5.606e-05 |
| confirmation101to200 | top2 | 58 | 0.091242 | 0.090473 | 0.090789 | 0.00071725 |
| confirmation101to200 | top3 | 58 | 0.119132 | 0.116785 | 0.117654 | 0.00205009 |

Lower Brier is better. A negative AI-minus-market delta favors AI.
These historical scores are not evidence that any new model improves future bets.

## Track 3: Prospectively frozen candidate validation
- Immutable T-10 shadow records: 57
- Independently result-matched shadows: 53
- Current evidence status: insufficient_prospective_evidence
- 100 prospective matched races is only a descriptive review milestone.
| Event | Paired races | Market Brier | 25%-AI Brier | 50%-AI Brier | Existing AI Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| win | 53 | 0.06001721 | 0.06001596 | 0.06001983 | 0.06004294 |
| top2 | 53 | 0.09305078 | 0.0931346 | 0.09325329 | 0.09359536 |
| top3 | 53 | 0.1194272 | 0.11967352 | 0.12007496 | 0.12134322 |

Do not infer profitability or promote a model from these descriptive comparisons.
Audit quality issues remain visible; the 300-R beta gate is separate.
