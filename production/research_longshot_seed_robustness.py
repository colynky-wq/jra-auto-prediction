"""Isolated seed sensitivity of historical longshot feature experiments."""
from __future__ import annotations

import hashlib
import json

import lightgbm as lgb
import numpy as np
import pandas as pd

import research_longshot_top3_v2 as v2
import research_longshot_group_ablation as ab
import research_longshot_context_ability as ca

SEEDS = (20261123, 20261212, 20261213)
FRACTIONS = (0.85, 1.0)
FULL = ab.FULL
NOSTYLE = tuple(f for f in FULL if f not in ("内枠先行", "脚質初角"))
VARIANTS = {"full": FULL, "without_style": NOSTYLE,
            "context_speed": FULL + ca.GENERIC + ca.CONTEXT,
            "context_without_style": NOSTYLE + ca.GENERIC + ca.CONTEXT}
OUTPUT = v2.ROOT / "research/model_candidates/longshot_seed_robustness_20261212"


def fit(data, cols, seed, fraction):
    y, baseline = v2.training_targets(data)
    ds = lgb.Dataset(ab.matrix(data, cols), label=y,
                     init_score=v2.logit(baseline), feature_name=list(cols))
    params = {**v2.PARAMS, "seed": seed, "feature_fraction_seed": seed,
              "feature_fraction": fraction}
    return lgb.train(params, ds, num_boost_round=ab.ROUNDS)


def main():
    ab.smoke()
    ca.smoke()
    h = pd.read_parquet(v2.HISTORY)
    assert list(h.columns) == v2.BASE_COLS
    speed = ca.prior_features(h)
    places = v2.place_history(h)
    safe = h.copy()
    safe["馬体重"] = pd.to_numeric(safe["馬体重"], errors="coerce").fillna(480.)
    def attach(data):
        d = v2.add_extras(v2.prepare_longshot(data), places)
        d = d.merge(speed, on=["レースID","馬番"], how="left", validate="one_to_one")
        for col in ca.GENERIC + ca.CONTEXT:
            d[col] = d[col].fillna(0.)
        return d
    older = attach(v2.prepare_history(safe))
    fit23, valid24, test25 = v2.split_longshot(older)
    fit25 = pd.concat([fit23, valid24, test25], ignore_index=True)
    test26 = attach(v2.prepare_2026(safe))
    report = {"researchOnly":True,"formalPredictionAIChanged":False,
              "candidatePromotionApproved":False,"autoBetEnabled":False,
              "sourceHistorySha256": hashlib.sha256(v2.HISTORY.read_bytes()).hexdigest(),
              "sourceRows":len(h),"seeds":SEEDS,"featureFractions":FRACTIONS,
              "variants":VARIANTS,"rounds":ab.ROUNDS,"periods":{},
              "limitations":["Previously studied closing-odds cohorts, not prospective T10.",
                 "Seeds are sensitivity settings, not independent race samples.",
                 "Do not select a seed, fraction or variant using these test results.",
                 "No individual interference/going correction and no return evaluation."]}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for year, train, test in (("2025",fit23,test25),("2026",fit25,test26)):
        assert train["日付"].max() < test["日付"].min()
        settings = []
        all_predictions = {k:[] for k in VARIANTS}
        for fraction in FRACTIONS:
            for seed in SEEDS:
                p = {k:ab.predict(test,fit(train,cols,seed,fraction),cols)
                     for k,cols in VARIANTS.items()}
                metrics = {k:ab.metrics(test,prob,p["full"]) for k,prob in p.items()}
                for k,prob in p.items():
                    all_predictions[k].append(prob)
                row = {"seed":seed,"featureFraction":fraction,"metrics":metrics}
                settings.append(row)
                print("SEED_ROBUSTNESS_SETTING",year,json.dumps(row,ensure_ascii=False),flush=True)
        # Equal averaging of every predeclared seed/fraction is a descriptive
        # variance-reduction comparison; no winner is picked from test years.
        ensemble = {k:np.mean(p,axis=0) for k,p in all_predictions.items()}
        combined = {k:ab.metrics(test,p,ensemble["full"]) for k,p in ensemble.items()}
        summary = {}
        for k in VARIANTS:
            delta = [r["metrics"][k]["equalRaceBrier"]-r["metrics"]["full"]["equalRaceBrier"]
                     for r in settings]
            summary[k] = {"meanDelta":float(np.mean(delta)),
                          "minDelta":float(np.min(delta)),"maxDelta":float(np.max(delta)),
                          "improvedSettings":int(np.sum(np.asarray(delta)<0)),
                          "settings":len(delta)}
        report["periods"][year] = {"settings":settings,"summary":summary,"ensemble":combined}
        print("SEED_ROBUSTNESS_SUMMARY",year,json.dumps({"summary":summary,"ensemble":combined},
              ensure_ascii=False),flush=True)
        (OUTPUT/"research.json").write_text(json.dumps(report,ensure_ascii=False,
             indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print("SEED_ROBUSTNESS_COMPLETE",report["sourceHistorySha256"],flush=True)


if __name__ == "__main__":
    main()
