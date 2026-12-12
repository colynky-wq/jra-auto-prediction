"""Research-only context-conditioned historical speed figures; no live changes."""
from __future__ import annotations

import argparse
import hashlib
import json

import numpy as np
import pandas as pd

import research_longshot_top3_v2 as v2
import research_longshot_group_ablation as ab
from research_speed_and_pace import time_reference

BASE = ab.FULL
GENERIC = ("abilityLast", "abilityRecent3", "abilityBest5", "abilityCount")
CONTEXT = ("abilitySameSurface", "abilitySameDistance", "abilitySurfaceCount",
           "abilityDistanceCount", "abilityTrend", "abilityRelativeToRecent",
           "abilityFieldRelative")
OUTPUT = v2.ROOT / "research/model_candidates/longshot_context_ability_20261212"


def prior_features(history):
    """All outcomes come from strictly earlier days; ambiguous horse-days excluded."""
    h = history.copy()
    h["日付"] = pd.to_datetime(h["日付"]).dt.normalize()
    h = h.sort_values(["日付", "レースID", "馬番"]).reset_index(drop=True)
    if h.duplicated(["レースID", "馬番"]).any():
        raise ValueError("duplicate runner")
    h["venue"] = h["レースID"].astype(str).str[4:6]
    h["distanceBand"] = h["距離"].floordiv(200)
    flat = ~h["障害"].fillna(True).astype(bool)
    winners = h.loc[flat & h["着順"].eq(1) & h["距離"].ge(800)
                    & h["タイム秒"].gt(0) & h["クラス"].notna()].copy()
    winners = winners.loc[~winners.duplicated("レースID", keep=False)].copy()
    winners["winnerPerKm"] = winners["タイム秒"] / winners["距離"] * 1000
    winners = winners.loc[winners.winnerPerKm.between(48, 85)].copy()
    local = time_reference(winners, ["venue","芝ダ","距離","クラス"], 20)
    fallback = time_reference(winners, ["芝ダ","距離","クラス"], 35)
    winners["ref"] = np.where(np.isfinite(local), local, fallback)
    winners["dev"] = (winners.winnerPerKm - winners.ref).clip(-6,6)
    daily = winners.groupby(["日付","venue","芝ダ"]).dev
    winners["variant"] = (daily.transform("sum") - winners.dev) / (daily.transform("count") + 2)
    by_race = winners.set_index("レースID")
    sec = h["タイム秒"] / h["距離"] * 1000
    figure = (h["レースID"].map(by_race.ref) + h["レースID"].map(by_race.variant)
              - sec.where(sec.between(48,100))).clip(-15,10)
    h["figure"] = figure.where(flat & h["着順"].notna())
    unique = h.loc[h["馬キー"].notna() & ~h.duplicated(["馬キー","日付"], keep=False)].copy()
    # Filter invalid rows before calculating history? No: keep calendar slots,
    # so counts reflect coverage among the most recent actual starts.
    g = unique.groupby("馬キー",sort=False).figure
    past = pd.concat([g.shift(k) for k in range(1,6)],axis=1)
    unique["abilityLast"] = past.iloc[:,0]
    unique["abilityRecent3"] = past.iloc[:,:3].mean(axis=1)
    unique["abilityBest5"] = past.max(axis=1)
    unique["abilityCount"] = past.notna().sum(axis=1)
    for keys, value, count in [
        (["馬キー","芝ダ"],"abilitySameSurface","abilitySurfaceCount"),
        (["馬キー","芝ダ","distanceBand"],"abilitySameDistance","abilityDistanceCount")]:
        group = unique.groupby(keys,sort=False).figure
        prior = pd.concat([group.shift(k) for k in range(1,6)],axis=1)
        unique[value] = prior.mean(axis=1)
        unique[count] = prior.notna().sum(axis=1)
    unique["abilityTrend"] = past.iloc[:,:2].mean(axis=1) - past.iloc[:,2:].mean(axis=1)
    unique["abilityRelativeToRecent"] = unique.abilitySameDistance - unique.abilityRecent3
    joined = h[["レースID","馬番"]].merge(
        unique[["レースID","馬番",*GENERIC,*CONTEXT[:-1]]],
        on=["レースID","馬番"],how="left",validate="one_to_one")
    joined["abilityFieldRelative"] = joined.abilitySameDistance - joined.groupby(
        "レースID",sort=False).abilitySameDistance.transform("mean")
    return joined


def smoke():
    dates = pd.date_range("2020-01-01", periods=50)
    rows = []
    for i,day in enumerate(dates):
        for n in (1,2):
            rows.append({"レースID":f"2020050101{i:02d}","日付":day,"馬番":n,
                         "馬キー":f"h{n}","芝ダ":"芝","距離":1600,
                         "クラス":"未勝利","障害":False,"着順":n,
                         "タイム秒":96+n/2+(i%3)/10})
    h = pd.DataFrame(rows)
    before = prior_features(h)
    changed = h.copy()
    changed.loc[changed["日付"].eq(dates[-1]),"タイム秒"] += 5
    after = prior_features(changed)
    pd.testing.assert_frame_equal(before,after)
    assert before.abilityCount.max() == 5
    assert before.abilitySameDistance.notna().any()
    # Strict date-level invariance including an ambiguous duplicate horse-day.
    duplicate = h.iloc[[-1]].copy()
    duplicate["レースID"] = "202005019999"
    dup = prior_features(pd.concat([h,duplicate],ignore_index=True))
    assert dup.loc[dup["レースID"].eq(duplicate.iloc[0]["レースID"]),"abilityLast"].isna().all()
    print("CONTEXT_ABILITY_SMOKE_OK",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke",action="store_true")
    args=parser.parse_args()
    smoke()
    if args.smoke:
        return
    h=pd.read_parquet(v2.HISTORY)
    if list(h.columns)!=v2.BASE_COLS:
        raise ValueError("history schema mismatch")
    prior=prior_features(h)
    places=v2.place_history(h)
    safe=h.copy()
    safe["馬体重"]=pd.to_numeric(safe["馬体重"],errors="coerce").fillna(480.)
    def attach(data):
        d=v2.add_extras(v2.prepare_longshot(data),places)
        d=d.merge(prior,on=["レースID","馬番"],how="left",validate="one_to_one")
        # Fixed zero imputation, counts distinguish absent speed observations.
        for col in GENERIC+CONTEXT:
            d[col]=d[col].fillna(0.)
        return d
    older=attach(v2.prepare_history(safe))
    fit23,valid24,test25=v2.split_longshot(older)
    fit25=pd.concat([fit23,valid24,test25],ignore_index=True)
    test26=attach(v2.prepare_2026(safe))
    variants={"full":BASE,"generic_speed":BASE+GENERIC,
              "context_speed":BASE+GENERIC+CONTEXT,
              "context_without_old_style":tuple(f for f in BASE if f not in ("内枠先行","脚質初角"))+GENERIC+CONTEXT}
    report={"researchOnly":True,"candidatePromotionApproved":False,
            "formalPredictionAIChanged":False,"autoBetEnabled":False,
            "sourceHistorySha256":hashlib.sha256(v2.HISTORY.read_bytes()).hexdigest(),
            "sourceRows":len(h),"rounds":ab.ROUNDS,"variants":variants,
            "limitations":["Closing odds, previously explored periods.",
                "Course/distance/class and retrospective past-day track variant; no explicit going condition.",
                "Not an individual pace or interference adjustment.",
                "Zero imputation plus coverage counts; no automatic promotion."],"periods":{}}
    OUTPUT.mkdir(parents=True,exist_ok=True)
    for year,fit,test in [("2025",fit23,test25),("2026",fit25,test26)]:
        assert fit["日付"].max()<test["日付"].min()
        full=ab.predict(test,ab.train(fit,BASE),BASE)
        _,market=v2.training_targets(test)
        scores={"market":ab.metrics(test,market,full),"full":ab.metrics(test,full,full)}
        for name,cols in variants.items():
            if name=="full":
                continue
            p=ab.predict(test,ab.train(fit,cols),cols)
            scores[name]=ab.metrics(test,p,full)
            print("CONTEXT_ABILITY_RESULT",year,name,json.dumps(scores[name],ensure_ascii=False),flush=True)
        report["periods"][year]={"metrics":scores,
            "genericCoverageHorses":int(test.abilityCount.gt(0).sum()),
            "sameDistanceCoverageHorses":int(test.abilityDistanceCount.gt(0).sum())}
        (OUTPUT/"research.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print("CONTEXT_ABILITY_COMPLETE",report["sourceHistorySha256"],flush=True)


if __name__=="__main__":
    main()
