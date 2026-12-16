# Codex-free research evidence recovery — 2026-12-16 JST
Research only. No new fitting, independent test, promotion, live recommendation, or production changes. Existing audit issues remain unresolved. Prior checkpoint: 968588b447cec8718eda13ce3d4f169b08ef24d4. This session recovered three previously unconfirmed historical CI outputs; no Codex execution.

## Cycle 1: pace/position interaction
PR #230 head cfc44f3287429e6d5c9474bc1f843d6ef530c1b3; CI checkout merge 98501648f05838a0a0106e8e1007450a7d033241.
Run https://github.com/colynky-wq/jra-auto-prediction/actions/runs/48966094658 job 150606132909 succeeded, including PACE_STRESS_SMOKE_OK and python -u production/research_longshot_pace_stress.py.
Equal-race Brier delta vs full baseline (negative is improvement), whole-race-date bootstrap 95%:
- 2025 (3143 races, 109 days, 27728 horse rows): pace components +0.0001274981 [0.0000253872, 0.0002231046]; pace stress +0.0000925937 [-0.0000059641, 0.0001878545].
- 2026 (2892 races, 100 days, 25181 rows): pace components -0.0000231193 [-0.0001005731, 0.0000554374]; pace stress +0.0000352383 [-0.0000490429, 0.0001216617].
Prior lap coverage 23305/27728 and 22118/25181. Not consistent improvement. Historical final odds, not T10 evidence. Artifact 16613099505 digest sha256:f4f476da71967aa07737b253f45b09575a4bd9f5312e709acde37e5f93973ba4.

## Cycle 2: going conditioned features
PR #229 head cf929725efe29869dc8e019a8135a43cc3ab07fe; run https://github.com/colynky-wq/jra-auto-prediction/actions/runs/48964744411 job 150601849844 success. GOING_CONDITION_SMOKE_OK and real-data log verified.
Going-conditioned delta vs full baseline:
- 2025 (3143 races,109 days): +0.0000630534 [-0.0000102689, 0.0001384366].
- 2026 (2713 races,94 days): -0.0000024750 [-0.0000566461, 0.0000507310].
Prior exact going coverage 18233/27728 and 16216/23540. No stable demonstrated improvement. Historical final going/odds not proof of pre-race provenance.

## Cycle 3: random seed / feature fraction robustness
PR #227 head c18392dd25b755323988d58b072b3b6e2c465c0e; run https://github.com/colynky-wq/jra-auto-prediction/actions/runs/48964280637 job 150600390894 success.
Without_style improves Brier in 6/6 fixed settings in each year; mean delta 2025 -0.0000189065, 2026 -0.0000093572. Equal-weight ensemble: 2025 delta -0.0000187233, day bootstrap95 [-0.0000461646, 0.0000073283]; 2026 delta -0.0000091347 [-0.0000332281, 0.0000154974]. Same 3143/2892 races, not 12 independent samples. Context speed improves 0/6 in 2025 and 6/6 in 2026. No stable statistically established superiority. Keep as exploratory evidence only, no promotion.

## Source provenance and next gate
Read production/formal_portfolio_capture.py and research/auto_engine/model_comparison_v2.py at c3984c40a6f512155e02e69747b7b6c44e4a9096. Bundle load validates fingerprint, input policy, record timing, exact three source paths (all_bet_v1/win, triple_v1/trio, wide_odds_live10) and source SHA256; record_first validates source capture windows and prediction identity. This does not establish feature availability in upstream history, or official result accuracy. Existing v2 market baseline uses normalized win market probabilities through Plackett-Luce, NOT direct trio market odds. Next: audit direct trio source coverage and timestamp/roster/full combination integrity on identical frozen cohort, read-only; then compare existing probability forecasts on exact common cohort with appropriate paired day-cluster uncertainty. Treat existing 257R as exploratory. No new thresholds, fitting or holdout reuse. Independently investigate historical feature provenance; do not repeat the three recovered CI jobs on unchanged data. All three legacy research runs share potentially overlapping cohorts; do not sum as independent sample. No paid service, Codex, main, fixed hypothesis, schedule or betting setting changes in this research record.
