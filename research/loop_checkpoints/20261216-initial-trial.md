# Initial loop trial — 2026-12-16 JST
Research only. No main, production, wagering, or fixed hypotheses changed.
Input snapshot: c3984c40a6f512155e02e69747b7b6c44e4a9096. Audit timestamp 2026-12-13T16:37:06+09:00. 257 matched races, 3604 horse rows, 8 unmatched, 90 quality issues. Exploratory only.

## Cycle 1: checkpoint portability (verified CI)
Workflow commit 16a65f629bf28889a9979d21eacac7b730aae942; run https://github.com/colynky-wq/jra-auto-prediction/actions/runs/49731301688.
All 3 jobs succeeded: first-stage, resume-separate-runner, restore-prior-workflow. Commands: python research/auto_engine/queue_v3.py --output <external-output> --max-jobs 1; then same command without max-jobs. Job 153197983835 log confirms skipped audit, dispatched 2, then all three skipped and dispatched 0. Queue validates output hashes and identical commit. Prototype uses explicit artifact restore; no automatic cross-run orchestration or new-commit resume.
Resumed artifact 16968218604 SHA256 52f29e25f9212c1c830611a8e1707b38ff96212f1740ff8df497158194a32a7e (retention until Dec 23); prior run 49617045700 artifact 16915343621.
## Cycle 2: retrieve existing model comparison output
Same cohort, existing run log, not a newly fitted model or independent test.
| outcome | market Brier | formal AI Brier | frozen coherent Brier |
|---|---:|---:|---:|
| win |0.06092066|0.06086134|0.06094422|
| wide |0.03381729|0.03388140|0.03378160|
| trio |0.00415922|0.00416527|0.00414881|
Frozen coherent binary log loss: win .21732062, wide .13032777, trio .02103669; market .21705898, .13048806, .02111581. Descriptive only, no confidence intervals verified here. No promotion or ROI conclusion.
## Cycle 3: feature availability gate
Log FEATURE_INVENTORY: race course and venue 257/257; winOddsFreshness 111/257; horse bodyWeight 3114/3604, bodyWeightChange 2997/3604; age, carriedWeight and jockey 3604/3604. No explicit running-style, pace, distance, going or rest keys in this frozen portfolio inventory. This is a presence check, not proof of absence in other inputs, timing provenance or leakage-free features. The exploratory pace PR #230 (cfc44f3287429e6d5c9474bc1f843d6ef530c1b3) describes past-date lap features with final odds; it cannot establish T10 feature availability. Its CI and actual results were not confirmed here. Space dashboard read only. Codex execution not verified.
## Stop / next
Registered queue jobs complete; do not rerun unchanged data. Block interaction fitting until pre-race source join and capture-time provenance are verified; investigate frozen source links via model_comparison_v2.load and separately inspect existing pace/distance/going history research. Register fixed comparison and missing-data rules before fitting. New independent evaluation only after Dec 16 and independently matched. No new model training or new independent races in this trial. Next scheduled research should read this checkpoint and verify underlying source fields before new hypothesis exploration.
