# KeibaAI Parallel Prediction Research (read-only)

Status: quality_limited_research_only
Source strict audit: 2026-12-05T14:46:29+09:00
Formal AI / betting unchanged; no automatic candidate promotion.

## Track 1: Collection and verification
- Verified aligned races: 177
- Independently matched races: 170
- Remaining matched races for the 300-R research gate: 130
- Formal capture misses: 64
- Outstanding quality issues: 71
- Pending selected settlements: 4

## Track 2: Fixed historical probability diagnostics
Scored races (within registered first 200 only): 170
| Cohort | Event | Races | AI Brier | Market Brier | Fixed 50:50 Brier | AI minus market |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| first100 | win | 98 | 0.057347 | 0.057252 | 0.05729 | 5.621e-05 |
| first100 | top2 | 98 | 0.10025 | 0.099737 | 0.099918 | 0.00057063 |
| first100 | top3 | 98 | 0.135205 | 0.13441 | 0.134472 | 0.00105233 |
| confirmation101to200 | win | 72 | 0.057729 | 0.057679 | 0.057694 | 6.484e-05 |
| confirmation101to200 | top2 | 72 | 0.093671 | 0.092857 | 0.093197 | 0.00074259 |
| confirmation101to200 | top3 | 72 | 0.122714 | 0.120643 | 0.121366 | 0.00146927 |

Lower Brier is better. A negative AI-minus-market delta favors AI.
These historical scores are not evidence that any new model improves future bets.

## Track 3: Prospectively frozen candidate validation
- Immutable T-10 shadow records: 73
- Independently result-matched shadows: 67
- Current evidence status: insufficient_prospective_evidence
- 100 prospective matched races is only a descriptive review milestone.
| Event | Paired races | Market Brier | 25%-AI Brier | 50%-AI Brier | Existing AI Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| win | 67 | 0.06135071 | 0.06135373 | 0.06136166 | 0.0613922 |
| top2 | 67 | 0.09766657 | 0.09776805 | 0.09790319 | 0.09827445 |
| top3 | 67 | 0.12614911 | 0.12623934 | 0.12648939 | 0.12746898 |

Do not infer profitability or promote a model from these descriptive comparisons.
Audit quality issues remain visible; the 300-R beta gate is separate.
