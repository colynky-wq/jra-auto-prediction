# KeibaAI Parallel Prediction Research (read-only)

Status: quality_limited_research_only
Source strict audit: 2026-11-30T14:52:23+09:00
Formal AI / betting unchanged; no automatic candidate promotion.

## Track 1: Collection and verification
- Verified aligned races: 159
- Independently matched races: 153
- Remaining matched races for the 300-R research gate: 147
- Formal capture misses: 63
- Outstanding quality issues: 69
- Pending selected settlements: 5

## Track 2: Fixed historical probability diagnostics
Scored races (within registered first 200 only): 153
| Cohort | Event | Races | AI Brier | Market Brier | Fixed 50:50 Brier | AI minus market |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| first100 | win | 98 | 0.057347 | 0.057252 | 0.05729 | 5.621e-05 |
| first100 | top2 | 98 | 0.10025 | 0.099737 | 0.099918 | 0.00057063 |
| first100 | top3 | 98 | 0.135205 | 0.13441 | 0.134472 | 0.00105233 |
| confirmation101to200 | win | 55 | 0.058086 | 0.05807 | 0.058067 | 3.731e-05 |
| confirmation101to200 | top2 | 55 | 0.092377 | 0.091692 | 0.091965 | 0.00065063 |
| confirmation101to200 | top3 | 55 | 0.119992 | 0.117493 | 0.11844 | 0.00219436 |

Lower Brier is better. A negative AI-minus-market delta favors AI.
These historical scores are not evidence that any new model improves future bets.

## Track 3: Prospectively frozen candidate validation
- Immutable T-10 shadow records: 55
- Independently result-matched shadows: 50
- Current evidence status: insufficient_prospective_evidence
- 100 prospective matched races is only a descriptive review milestone.
| Event | Paired races | Market Brier | 25%-AI Brier | 50%-AI Brier | Existing AI Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| win | 50 | 0.06107687 | 0.06106988 | 0.0610681 | 0.06108015 |
| top2 | 50 | 0.09435597 | 0.09441798 | 0.09451548 | 0.09481689 |
| top3 | 50 | 0.12017627 | 0.12046129 | 0.12090074 | 0.12224293 |

Do not infer profitability or promote a model from these descriptive comparisons.
Audit quality issues remain visible; the 300-R beta gate is separate.
