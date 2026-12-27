"""Research-only, retrained feature-group ablation on identical historical cohorts.

Fixed 155 boosting rounds and unit residual weight for every group (V2's
previously selected configuration). Closing odds, not prospective T-10.
No model publication, wager generation, or mutation of existing evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

import research_longshot_top3_v2 as v2

FULL = tuple(v2.FEATURE_SETS["place_and_market"])
GROUPS = {
    "recent_form": ("前走上がり差f", "前走人気f", "前走着順率f", "前走秒差f",
                    "placeLast3V2", "placeLast5V2", "finishLast3V2", "bestFinishLast5V2"),
    "surface_distance_history": ("同芝ダ回数c", "同芝ダ平均", "同距離帯回数c",
                                 "同距離帯平均", "placeSurfaceV2", "placeDistanceV2"),
    "experience": ("1着率", "出走数c", "平均着順", "placeHistoryLogV2"),
    "market_context": ("marketTop3LogitV2", "logWinOddsV2", "popularityFractionV2"),
    "jockey_trainer": ("乗り替わり", "調教師log数", "調教師勝率", "調教師複勝率",
                       "騎手log数", "騎手勝率", "騎手複勝率"),
    "pace_style": ("内枠先行", "脚質初角"),
    "body_weight": ("増減f", "増減絶対", "馬体重f"),
    "class_distance_change": ("クラス値f", "クラス差", "昇級", "降級",
                              "芝ダ替わり", "距離変化", "placeClassV2"),
    "rest": ("log間隔",),
    "composite_score": ("点数差",),
}
ROUNDS = 155
OUTPUT = v2.ROOT / "research" / "model_candidates" / "longshot_group_ablation_20261212"


def specs():
    assert len(FULL) == 47 and len(set(FULL)) == len(FULL)
    assert all(set(g) <= set(FULL) for g in GROUPS.values())
    flat = [f for g in GROUPS.values() for f in g]
    assert len(flat) == len(set(flat))
    return {"full": FULL, **{
        "without_" + name: tuple(f for f in FULL if f not in group)
        for name, group in GROUPS.items()
    }}


def matrix(data, features):
    x = data.loc[:, list(features)].astype(np.float32)
    if not np.isfinite(x.to_numpy()).all():
        raise ValueError("nonfinite feature matrix")
    return x


def train(data, features):
    y, baseline = v2.training_targets(data)
    ds = lgb.Dataset(matrix(data, features), label=y, init_score=v2.logit(baseline),
                     feature_name=list(features))
    return lgb.train(v2.PARAMS, ds, num_boost_round=ROUNDS)


def predict(data, model, features):
    if model.feature_name() != list(features):
        raise ValueError("feature order mismatch")
    _, baseline = v2.training_targets(data)
    return v2.sigmoid(v2.logit(baseline) + model.predict(
        matrix(data, features), raw_score=True, validate_features=True, num_threads=2))


def metrics(data, p, reference):
    y, _ = v2.training_targets(data)
    p = np.clip(p, 1e-12, 1 - 1e-12)
    loss = -y * np.log(p) - (1-y) * np.log1p(-p)
    keys = data["レースID"].astype(str).to_numpy()
    picks = v2.top_picks(data, p)
    ref_picks = v2.top_picks(data, reference)
    if picks["race"].tolist() != ref_picks["race"].tolist():
        raise ValueError("race cohort changed")
    return {
        "equalRaceBrier": float(v2.race_losses(data, p).mean()),
        "equalRaceLogLoss": float(pd.Series(loss).groupby(keys).mean().mean()),
        "topPickHits": int((picks["着順"] <= 3).sum()),
        "races": len(picks), "horses": len(data),
        "pairedBrierVsFull": v2.paired(data, p, reference),
        "topPickChangesVsFull": int((picks["馬番"].to_numpy() != ref_picks["馬番"].to_numpy()).sum()),
    }


def smoke():
    s = specs()
    assert len(s) == 11
    assert all(len(s["without_" + k]) == len(FULL) - len(g) for k,g in GROUPS.items())
    assert all(not set(s["without_" + k]) & set(g) for k,g in GROUPS.items())
    print("ABLATION_SPEC_CHECK_OK", len(s))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    smoke()
    if args.smoke:
        return
    source = v2.HISTORY
    if not source.is_file():
        raise FileNotFoundError(source)
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    hist = pd.read_parquet(source)
    if list(hist.columns) != v2.BASE_COLS:
        raise ValueError("history schema mismatch")
    priors = v2.place_history(hist)
    safe = hist.copy()
    safe["馬体重"] = pd.to_numeric(safe["馬体重"], errors="coerce").fillna(480.)
    older = v2.add_extras(v2.prepare_longshot(v2.prepare_history(safe)), priors)
    train23, valid24, test25 = v2.split_longshot(older)
    train25 = pd.concat([train23, valid24, test25], ignore_index=True)
    test26 = v2.add_extras(v2.prepare_longshot(v2.prepare_2026(safe)), priors)
    assert train25["日付"].max() < test26["日付"].min()
    report = {"version": "longshot-group-ablation-20261212-v1",
              "researchOnly": True, "formalPredictionAIChanged": False,
              "candidatePromotionApproved": False, "autoBetEnabled": False,
              "sourceHistorySha256": source_sha, "sourceRows": len(hist),
              "rounds": ROUNDS, "groups": GROUPS, "featureSets": specs(),
              "limitations": [
                  "Closing odds; not prospective T-10 or profit evidence.",
                  "Previously examined years; not pristine holdouts.",
                  "Fixed common rounds isolate feature changes; not individually tuned.",
                  "Market baseline retained for every ablation including market_context.",
                  "Correlated or composite features may retain removed information.",
                  "No causal interpretation; multiple comparisons exploratory."
              ], "periods": {}}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, fit, test in (("2025", train23, test25), ("2026", train25, test26)):
        full = predict(test, train(fit, FULL), FULL)
        _, market = v2.training_targets(test)
        results = {"market": metrics(test, market, full),
                   "full": metrics(test, full, full)}
        for key, features in specs().items():
            if key == "full":
                continue
            p = predict(test, train(fit, features), features)
            results[key] = metrics(test, p, full)
            print("ABLATION_RESULT", name, key, json.dumps(results[key], ensure_ascii=False), flush=True)
        report["periods"][name] = results
        (OUTPUT / "research.json").write_text(json.dumps(
            report, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print("ABLATION_COMPLETE", source_sha, flush=True)


if __name__ == "__main__":
    main()
