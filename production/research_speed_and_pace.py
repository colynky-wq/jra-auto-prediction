"""Chronological ablation of past speed figures and field pace for Top3 and Wide."""
from __future__ import annotations

import argparse
from functools import lru_cache
import hashlib
from itertools import combinations
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.special import expit

from feature_engine import ALLF, add_features, add_rating
from longshot_v5_lap_features import load as load_laps
from research_longshot_wide_coherent import market_triples
from train_longshot_top3 import PARAMS, logit, odds_underdog
from train_top2_top3_models import plackett_luce_top2_top3

ROOT = Path(__file__).resolve().parents[1]
SEED = 20261210
SPEED = ["lastSpeed", "recentSpeed", "bestSpeed", "courseAdjustedSpeedCount"]
PRESSURE = ["fieldEarlyMean", "fieldEarlyTop3", "otherLeaderRate", "styleCoverage",
            "leaderCompetition", "paceFitFast", "paceFitSlow"]
FIXED_COLUMNS = ALLF + ["venue", "classCode", "distanceM", "isDirt"]


def time_reference(races, keys, minimum):
    """Each reference uses winner times from strictly earlier calendar days."""
    daily = races.groupby(keys + ["日付"], observed=True).winnerPerKm.agg(["sum", "count"]).reset_index()
    g = daily.groupby(keys, observed=True)
    previous_n = g["count"].cumsum() - daily["count"]
    previous_sum = g["sum"].cumsum() - daily["sum"]
    daily["reference"] = previous_sum.div(previous_n.where(previous_n >= minimum))
    return races[keys + ["日付"]].merge(
        daily[keys + ["日付", "reference"]], on=keys + ["日付"], validate="many_to_one"
    ).reference.to_numpy()


def speed_features(h):
    winners = h.loc[h["着順"].eq(1) & ~h["障害"] & h["タイム秒"].gt(0)
                    & h["距離"].ge(800) & h["クラス"].notna()].copy()
    winners = winners.loc[~winners.duplicated("レースID", keep=False)].copy()
    winners["winnerPerKm"] = winners["タイム秒"].div(winners["距離"]).mul(1000)
    winners = winners.loc[winners.winnerPerKm.between(48, 85)].copy()
    local = time_reference(winners, ["venue", "芝ダ", "距離", "クラス"], 20)
    fallback = time_reference(winners, ["芝ダ", "距離", "クラス"], 35)
    winners["ref"] = np.where(np.isfinite(local), local, fallback)
    winners["deviation"] = (winners.winnerPerKm-winners.ref).clip(-6, 6)
    daily = winners.groupby(["日付", "venue", "芝ダ"]).deviation
    # Exclude the race itself and shrink days with few comparable races.
    winners["trackVariant"] = (daily.transform("sum") - winners.deviation) / (daily.transform("count") + 2)
    adjusted = winners.set_index("レースID")
    own_time = h["タイム秒"].div(h["距離"]).mul(1000)
    figure = (h["レースID"].map(adjusted.ref) + h["レースID"].map(adjusted.trackVariant)
              - own_time.where(own_time.between(48, 100))).clip(-15, 10)
    figure = figure.mask(h["障害"] | h["着順"].isna() | h.duplicated(["日付", "馬キー"], keep=False))
    g = figure.groupby(h["馬キー"], sort=False)
    past = pd.concat([g.shift(k) for k in range(1, 6)], axis=1)
    h["lastSpeed"] = past.iloc[:, 0]
    h["recentSpeed"] = past.iloc[:, :3].mean(axis=1)
    h["bestSpeed"] = past.max(axis=1)
    h["courseAdjustedSpeedCount"] = past.notna().sum(axis=1)
    return h


def pressure_features(h, laps):
    """Model inputs use field composition, prior official laps and past finishes."""
    front = (h["初角"].div(h["頭数"]) <= .25).astype(float)
    front = front.where(h["初角"].notna() & h["初角"].gt(0) & ~h["障害"])
    g = front.groupby(h["馬キー"])
    previous = pd.concat([g.shift(k) for k in range(1, 6)], axis=1)
    n = previous.notna().sum(axis=1)
    h["frontRate"] = (previous.sum(axis=1) + .5)/(n + 2)
    h["knownStyle"] = n.ge(2)
    field = h.groupby("レースID")
    h["fieldEarlyMean"] = field.frontRate.transform("mean")
    h["fieldEarlyTop3"] = field.frontRate.transform(lambda p: p.nlargest(3).mean())
    h["styleCoverage"] = field.knownStyle.transform("mean")
    h["otherLeaderRate"] = (field.frontRate.transform("sum") - h.frontRate)/(h["頭数"]-1)
    h["leaderCompetition"] = h.frontRate*h.otherLeaderRate
    # Learn how this horse ran when the historical race's pace was fast/slow.
    # A slow/fast label is formed against previous dates of the same course.
    metadata = h.drop_duplicates("レースID").set_index("レースID")
    pace = pd.DataFrame.from_records(
        [dict(race=rid, day=pd.Timestamp(r["raceDate"]), course=r["courseDetail"],
              distance=r["distanceM"], venue=rid[4:6], surface=r["surface"],
              seconds=r["earlyRecordedTimeSeconds"], point=r["earlyRecordedDistanceM"])
         for rid, r in laps.items() if r is not None and rid in metadata.index]
    )
    pace = pace.sort_values(["day", "race"])
    observed = metadata.loc[pace.race]
    if (not np.array_equal(observed["日付"].to_numpy(), pace.day.to_numpy())
            or not np.array_equal(observed["距離"].to_numpy(), pace.distance.to_numpy())
            or not np.array_equal(observed["芝ダ"].to_numpy(), pace.surface.to_numpy())):
        raise ValueError("lap / history identity differs")
    pace["style"] = ""
    for _, course in pace.groupby(["venue", "surface", "distance", "point", "course"]):
        history = []
        for _, day in course.groupby("day", sort=True):
            if len(history) >= 20:
                low, high = np.quantile(history, [.25, .75])
                pace.loc[day.index, "style"] = np.where(day.seconds < low, "Fast",
                                                     np.where(day.seconds > high, "Slow", "Middle"))
            history.extend(day.seconds.tolist())
    label = h["レースID"].map(pace.set_index("race")["style"])
    for pace_name in ("Fast", "Slow"):
        outcomes = h["着順"].le(3).astype(float).where(h["着順"].notna() & label.eq(pace_name))
        outcomes = outcomes.mask(h.duplicated(["日付", "馬キー"], keep=False))
        grouped = outcomes.groupby(h["馬キー"], sort=False)
        hits = grouped.cumsum().groupby(h["馬キー"]).ffill().fillna(0)
        visits = outcomes.notna().groupby(h["馬キー"]).cumsum()
        previous_hits = hits.groupby(h["馬キー"]).shift().fillna(0)
        previous_visits = visits.groupby(h["馬キー"]).shift().fillna(0)
        h["paceFit" + pace_name] = (previous_hits + .9)/(previous_visits + 4)
    return {"lapRaces": len(pace), "labeledPaceRaces": int(pace["style"].ne("").sum()),
            "labeledByYear": {str(k): int(v) for k,v in pace.loc[pace["style"].ne("")].groupby(pace.day.dt.year).size().items()}}


@lru_cache(maxsize=20)
def wide_indices(n):
    triples = np.array(list(combinations(range(n), 3)))
    pairs = np.array(list(combinations(range(n), 2)))
    lookup = np.zeros((n,n), dtype=int)
    lookup[pairs[:,0],pairs[:,1]] = np.arange(len(pairs))
    a,b,c = triples.T
    edges = np.column_stack((lookup[a,b],lookup[a,c],lookup[b,c]))
    return triples, pairs, edges


def wide_summary(df, models):
    rows = []
    for rid, g in df.groupby("レースID", sort=False):
        n = len(g)
        triples, pairs, edges = wide_indices(n)
        odds = g["単勝オッズ"].to_numpy()
        mass = market_triples(1/odds, triples)
        short = odds_underdog(g["人気"], odds)
        ap, bp = pairs.T
        active = short[ap] | short[bp]
        if active.sum() < 3:
            continue
        horse_hit = g["複勝"].astype(bool).to_numpy()
        hits = horse_hit[ap] & horse_hit[bp]
        for model in models:
            if model == "market":
                p = mass
            else:
                adjusted = (g[model].to_numpy() - logit(g.market3))
                weighted = mass * np.exp(np.clip(adjusted[triples].sum(1), -15, 15))
                p = weighted / weighted.sum()
            marginal = np.bincount(edges.ravel(), weights=np.repeat(p, 3), minlength=len(pairs))
            if not np.isclose(marginal.sum(), 3):
                raise ValueError("wide marginal mass mismatch")
            ranks = np.argsort(-marginal[active], kind="stable")[:3]
            y = hits[active]
            rows.append((g["日付"].iloc[0], rid, model, ((marginal[active]-y)**2).mean(), int(y[ranks].any())))
    return pd.DataFrame(rows, columns=["day","race","model","brier","hit"])


def aggregate(rows):
    ref = rows.loc[rows.model.eq("base")].set_index("race")
    summary = {}
    for model, frame in rows.groupby("model"):
        frame = frame.set_index("race")
        delta = frame.brier - ref.brier
        delta_by_day = frame.assign(delta=delta).groupby("day").delta.agg(["sum","size"])
        ci = None
        if len(delta_by_day) >= 20:
            sample = np.random.default_rng(SEED).integers(len(delta_by_day), size=(3000,len(delta_by_day)))
            estimates = delta_by_day["sum"].to_numpy()[sample].sum(1)/delta_by_day["size"].to_numpy()[sample].sum(1)
            ci = np.quantile(estimates,[.025,.975]).tolist()
        summary[model] = {"races": len(frame), "days": len(delta_by_day), "brier": frame.brier.mean(),
                          "hits": int(frame.hit.sum()), "pairedDeltaVsBase95": ci}
    return summary


def top3_summary(frame, models, subset):
    data = frame.loc[subset].copy()
    rows = []
    for model in models:
        p = data.market3 if model == "market" else expit(data[model])
        scores = data.assign(p=p, err=(p-data["複勝"])**2)
        for rid, g in scores.groupby("レースID", sort=False):
            rows.append((g["日付"].iloc[0], rid, model, g.err.mean(), int(g.loc[g.p.idxmax(),"複勝"])))
    return aggregate(pd.DataFrame(rows, columns=["day","race","model","brier","hit"]))


def compare(path, lap_root):
    h = pd.read_parquet(path).sort_values(["日付","レースID","馬番"]).reset_index(drop=True)
    if h.duplicated(["レースID","馬番"]).any():
        raise ValueError("duplicate history runner")
    h["venue"] = h["レースID"].str[4:6].astype(int)
    h["distanceM"] = h["距離"]
    h["isDirt"] = h["芝ダ"].eq("ダ").astype(int)
    h["classCode"] = h["クラス"].map({"新馬":0,"未勝利":1,"1勝":2,"2勝":3,"3勝":4,"OP":5})
    h["馬体重"] = h["馬体重"].fillna(h.loc[h["日付"].dt.year < 2024,"馬体重"].median())
    h = speed_features(h)
    metadata = {}
    variants = {"base": FIXED_COLUMNS, "speed": FIXED_COLUMNS+SPEED}
    if lap_root is not None:
        laps, meta = load_laps(lap_root)
        metadata = {**meta, **pressure_features(h,laps)}
        variants["pace"] = FIXED_COLUMNS+PRESSURE
        variants["speedAndPace"] = FIXED_COLUMNS+SPEED+PRESSURE
    d = add_features(add_rating(h))
    d = d.loc[d["対象"] & d["着順"].notna() & d["頭数"].ge(8) & d["単勝オッズ"].ge(1)].copy()
    counts = d.groupby("レースID")["馬番"].transform("size")
    good = d.groupby("レースID")["着順"].transform(lambda rank: all(rank.eq(k).sum() == 1 for k in (1,2,3)))
    d = d.loc[counts.eq(d["頭数"]) & good & d["日付"].dt.year.ge(2018)].reset_index(drop=True)
    _, d["market3"] = plackett_luce_top2_top3(d)
    train = d.loc[d["日付"].dt.year.le(2024)]
    test = d.loc[d["日付"].dt.year.ge(2025)].copy()
    for name,cols in variants.items():
        dt = lgb.Dataset(train[cols].astype(float),label=train["複勝"],init_score=logit(train.market3))
        model = lgb.train({**PARAMS,"feature_fraction":1.0},dt,num_boost_round=160)
        test[name] = logit(test.market3)+model.predict(test[cols].astype(float),raw_score=True,num_threads=2)
    all_models = ["market",*variants]
    results = {}
    for year,g in test.groupby(test["日付"].dt.year):
        long = odds_underdog(g["人気"],g["単勝オッズ"])
        results[str(year)] = {
            "first": g["日付"].min().date().isoformat(),
            "last": g["日付"].max().date().isoformat(),
            "speedHistoryHorses": int(g.courseAdjustedSpeedCount.gt(0).sum()),
            "horses":len(g),
            "allTop3":top3_summary(g,all_models,np.ones(len(g),dtype=bool)),
            "longshotTop3":top3_summary(g,all_models,long),
            "wideWithLongshot":aggregate(wide_summary(g,all_models)),
            "oddsBands":{f"{lo:g}to{hi:g}":top3_summary(
                g,all_models,long & g["単勝オッズ"].ge(lo) & g["単勝オッズ"].lt(hi))
                         for lo,hi in ((10,20),(20,50),(50,100),(100,float("inf")))},
        }
    return dict(researchOnly=True, usesClosingOdds=True, historySHA256=hashlib.sha256(path.read_bytes()).hexdigest(),
                fitStart=2018,fitEnd=2024,trainingRaces=train["レースID"].nunique(),laps=metadata,results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=ROOT/"production/production_history.parquet")
    parser.add_argument("--laps", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.history,args.laps)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
