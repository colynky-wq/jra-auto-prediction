"""Attribute changes in probability errors and hypothetical net proceeds to calibration inputs."""
import argparse
from itertools import combinations
from math import comb
from pathlib import Path

import numpy as np
import pandas as pd

from research_longshot_rank_changes import build_panel
from research_longshot_trust import FEATURES, HISTORY_END, conflicts, predict
from research_longshot_win_portfolio import interval


SUBSETS = [cols for size in range(len(FEATURES)+1) for cols in combinations(FEATURES, size)]
FULL = tuple(FEATURES)


def by_band(train, test):
    stats = train.groupby("band")[["win", "prior"]].sum()
    factor = (stats.win + 10)/(stats.prior + 10)
    return np.minimum(test.prior * test.band.map(factor).fillna(1), 1-1e-9)


def compare_years(frame, years):
    results = []
    for year in years:
        train = frame[frame.year.lt(year)]
        test = frame[frame.year.eq(year)].copy()
        values = {cols: predict(train, test, features=cols) for cols in SUBSETS}
        test["bands"] = by_band(train, test)
        for i, cols in enumerate(SUBSETS):
            test[f"subset{i}"] = values[cols]
        results.append(test)
    return pd.concat(results)


def subset_columns():
    return {features: f"subset{i}" for i,features in enumerate(SUBSETS)}


def attribution(frame, period):
    columns = subset_columns()
    probabilities = frame[list(columns.values())].to_numpy()
    errors = (probabilities-frame.win.to_numpy()[:,None])**2
    selected = probabilities*frame.odds.to_numpy()[:,None] >= 1
    net = selected * (6*frame.yen.to_numpy()[:,None]-600)
    rows = []
    for metric, outcome in (("brier",errors), ("net",net)):
        total = np.zeros(len(frame))
        for feature in FEATURES:
            contribution = np.zeros(len(frame))
            for i, subset in enumerate(SUBSETS):
                if feature in subset:
                    continue
                with_feature = tuple(f for f in FEATURES if f in subset or f == feature)
                j = SUBSETS.index(with_feature)
                weight = 1/(len(FEATURES)*comb(len(FEATURES)-1,len(subset)))
                contribution += weight*(outcome[:,j]-outcome[:,i])
            total += contribution
            lo, hi = interval(frame.day,contribution)
            rows.append(dict(period=period,metric=metric,feature=feature,
                             perRace=contribution.mean(),low=lo,high=hi,
                             totalYen=contribution.sum() if metric=="net" else np.nan))
        if not np.allclose(total,outcome[:,-1]-outcome[:,0],atol=1e-8):
            raise ValueError("subset attribution does not reconcile")
    return rows


def summary(frame, period, key, column):
    p = frame[column]
    selected = p*frame.odds >= 1
    bets = frame[selected]
    returns = bets.yen
    actual = int(returns.sum())*6
    stake = 600*len(bets)
    err = (p-frame.win)**2
    diff = err-(frame.prior-frame.win)**2
    lo,hi = interval(frame.day,diff)
    roi_low,roi_high = interval(bets.day,returns)
    return dict(period=period,model=key,races=len(frame),brier=err.mean(),
                brierDelta=diff.mean(),deltaLow=lo,deltaHigh=hi,
                played=len(bets),forecastHits=p[selected].sum(),hits=int(bets.win.sum()),
                hitPct=100*bets.win.mean(),forecastROI=100*(p[selected]*bets.odds).mean(),
                roi=returns.mean(),roiLow=roi_low,roiHigh=roi_high,
                stake=stake,paid=actual,net=actual-stake,
                netWithoutMax=actual-stake-6*returns.max() if len(bets) else None)


def paired_review(f, period):
    """Hold calendar days together while comparing different entry sets."""
    new = f.bands*f.odds >= 1
    old = f[subset_columns()[FULL]]*f.odds >= 1
    rows = []
    for label, reference in (("full",old), ("all",f.odds.gt(0))):
        added = new & ~reference
        removed = reference & ~new
        net = 6*f.yen - 600
        gain = int(net[added].sum())
        lost = int(net[removed].sum())
        row = dict(period=period,reference=label,retained=int((reference & new).sum()),
                   added=int(added.sum()),removed=int(removed.sum()),addedHits=int(f.win[added].sum()),
                   removedHits=int(f.win[removed].sum()),addedNet=gain,removedNet=lost,netChange=gain-lost)
        daily = pd.DataFrame(dict(day=f.day,entered=new.astype(int),base=reference.astype(int),
                                  hits=f.win*new,baseHits=f.win*reference,
                                  returns=f.yen*new,baseReturns=f.yen*reference)).groupby("day").sum()
        n = len(daily)
        if n>=20 and new.any() and reference.any():
            weights = np.random.default_rng(20261212).multinomial(n,np.full(n,1/n),size=3000)
            entered, base, hits, base_hits, paid, base_paid = (weights @ daily.to_numpy()).T
            keep = (entered>0) & (base>0)
            for metric, values, other, scale in (("hit",hits,base_hits,100),("roi",paid,base_paid,1)):
                delta = scale*(values[keep]/entered[keep]-other[keep]/base[keep])
                row[metric+"Low"],row[metric+"High"] = np.quantile(delta,[.025,.975])
        rows.append(row)
    return rows


def report(panel,folder):
    f = conflicts(panel)
    f["band"] = np.digitize(f.odds,[15,20,30])
    history = compare_years(f[f.year.ge(2019)],range(2022,2027))
    earlier = compare_years(f[f.year.le(2021)],range(2019,2022))
    live = history[history.day.gt(HISTORY_END)]
    history = history[history.day.le(HISTORY_END)]
    if (len(earlier),len(history),len(live)) != (1326,1837,6):
        raise ValueError("unexpected comparison population")
    panels = {str(year): part for year,part in history.groupby("year")}
    panels.update(diagnostic=earlier,early=history[history.year.le(2024)],
                  recent=history[history.year.ge(2025)],pooled=history,prerace=live)
    cols = subset_columns()
    models = {"raw":"prior", "intercept":cols[()], "full":cols[FULL], "bands":"bands"}
    omissions = {"without_"+k:cols[tuple(f for f in FEATURES if f!=k)] for k in FEATURES}
    rows, effects, bands, paired = [], [], [], []
    for period, part in panels.items():
        for model, column in {**models,**omissions}.items():
            rows.append(summary(part,period,model,column))
        effects.extend(attribution(part,period))
        paired.extend(paired_review(part,period))
        for band, section in part.groupby("band"):
            for model,column in models.items():
                row = summary(section,period,model,column)
                row.update(minOdds=[10,15,20,30][band],totalWins=int(section.win.sum()),
                           allExpectedHits=section[column].sum(),allROI=section.yen.mean())
                bands.append(row)
    for filename, values in (("models",rows),("effects",effects),("bands",bands),("paired",paired)):
        pd.DataFrame(values).to_csv(folder/(filename+".csv"),index=False,float_format="%.10f")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book","receipts","output","history","report"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    args = parser.parse_args()
    report(build_panel(args,first_year=2016),args.report)
