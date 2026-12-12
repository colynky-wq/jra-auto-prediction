"""Walk-forward comparisons of horse rankings within each race's outsider group."""
import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from research_longshot_win_portfolio import (
    HISTORY_SHA, interval, prior_features, race_features, rank_dogs,
)
from review_longshot_win_portfolio import frozen_inputs


EXTRA = ("lastSurprise", "meanSurprise", "surpriseSD", "pastMarket")
COMPARISONS = (("prior", "market"), ("adjusted", "market"), ("adjusted", "prior"))


def past_surprises(history, entries):
    """Compute prior five starts' actual minus market-expected share of rivals beaten."""
    h = history.sort_values(["日付", "レースID", "馬番"]).reset_index(drop=True)
    group = h.groupby("レースID", sort=False)
    count = group["馬番"].transform("size")
    valid = (h["単勝オッズ"].ge(1) & h["着順"].gt(0) & h["頭数"].eq(count)
             & count.gt(1) & ~h["障害"].fillna(False).astype(bool))
    valid = valid.groupby(h["レースID"]).transform("all")
    weights = (1/h["単勝オッズ"]).where(valid, 0).to_numpy()
    field = group.ngroup().to_numpy()
    slot = group.cumcount().to_numpy()
    matrix = np.zeros((group.ngroups, int(count.max())))
    matrix[field, slot] = weights
    # Each other horse beats this one with probability w_other / (w_self + w_other).
    expected = np.zeros(len(h))
    for other in matrix.T:
        rival = other[field]
        expected += rival / np.where(weights > 0, weights+rival, 1)
    expected -= .5  # remove self comparison
    h["surprise"] = ((expected - (h["着順"]-1))/(count-1)).where(valid)
    mass = pd.Series(weights).groupby(field).transform("sum")
    h["prob"] = weights / mass.where(mass.gt(0))
    past = h[["馬キー","日付","レースID","馬番","surprise","prob"]].copy()
    # Infer each later date from November history only, even for repeat starters.
    later = entries[["馬キー","日付","レースID","馬番"]].copy()
    combined = pd.concat([past,later],ignore_index=True)
    by_horse = past.groupby("馬キー",sort=False)

    def lag_table(key):
        lagged = pd.concat([by_horse[key].shift(i) for i in range(1,6)],axis=1)
        lagged.columns = range(5)
        final = pd.concat([past[key],lagged.iloc[:,:4]],axis=1)
        final.columns = range(5)
        final.index = past["馬キー"]
        final = final[~final.index.duplicated(keep="last")]
        return pd.concat([lagged,final.reindex(later["馬キー"])],ignore_index=True)

    surprises = lag_table("surprise")
    combined["lastSurprise"] = surprises[0]
    combined["meanSurprise"] = surprises.sum(axis=1)/(surprises.count(axis=1)+2)
    combined["surpriseSD"] = surprises.std(axis=1)
    combined["pastMarket"] = lag_table("prob").mean(axis=1)
    return combined[["レースID","馬番",*EXTRA]]


def rank_band(sample, races, cutoff, limit):
    band = sample[sample["単勝オッズ"].lt(limit) & sample.id.map(races.dogs).ge(3)]
    fields = band.groupby("id").agg(day=("日付","first"), y=("win","sum"),
                                   full=("market","sum"), size=("id","size"))
    # Only races with competing candidates identify the within-band order.
    fields.loc[fields["size"].lt(2), "y"] = 0
    return rank_dogs(band, fields, cutoff).ai


def build_panel(args, *, first_year=2019, band_limit=None):
    if hashlib.sha256(args.history.read_bytes()).hexdigest() != HISTORY_SHA:
        raise ValueError("history changed")
    history = pd.read_parquet(args.history)
    settled,races,entries = frozen_inputs(args)
    prior = prior_features(history,entries)
    signals = past_surprises(history,entries)
    features = prior.merge(signals,on=["レースID","馬番"],how="left",validate="one_to_one")
    horses,r = race_features(features,start=2015)
    # Fix group probability to the normalized market sum for both models.
    r["full"] = r.raw
    dogs = horses[horses.dog].copy()
    dogs["year"] = dogs["日付"].dt.year
    panels = []
    for year in range(first_year,2027):
        sample = dogs[dogs.year.le(year)]
        old = rank_dogs(sample,r,year-1)
        new = rank_dogs(sample,r,year-1,extra=EXTRA)
        test = old[old.year.eq(year) & old.id.map(r.dogs).ge(3)].copy()
        test["prior"] = test.ai
        test["adjusted"] = new.loc[test.index,"ai"]
        for model in ("prior","adjusted"):
            if not np.allclose(test.groupby("id")[model].sum(), r.raw.reindex(sorted(test.id.unique()))):
                raise ValueError("inconsistent outsider probability mass")
        columns = ["id","日付","year","number","win","yen","odds","market","prior","adjusted"]
        if band_limit is not None:
            test["specialist"] = rank_band(sample, r, year-1, band_limit)
            columns.append("specialist")
        panels.append(test[columns])
    d = pd.concat(panels,ignore_index=True).rename(columns={"日付":"day"})
    later = d.day.gt(history["日付"].max())
    if d.loc[later,"id"].nunique()!=77 or set(d.loc[later,"id"])!=set(races.index[races.dogs>=3]):
        raise ValueError("later cohort changed")
    keys = pd.MultiIndex.from_frame(d.loc[later,["id","number"]])
    pay = settled.set_index(["id","number"]).yen.loc[keys].to_numpy()
    d.loc[later,"yen"] = pay
    d.loc[later,"win"] = (pay>0).astype(int)
    if not d.loc[later,"win"].eq(d.loc[later,"number"].eq(d.loc[later,"id"].map(races.winner))).all():
        raise ValueError("later winner mismatch")
    return d


def ranked_outcomes(d):
    race = d.groupby("id").agg(day=("day","first"),year=("year","first"),won=("win","max"))
    for model in ("market","prior","adjusted"):
        race[model+"Error"] = ((d[model]-d.win)**2).groupby(d.id).mean()
        order = d.sort_values([model,"odds","number"],ascending=[False,True,True]).copy()
        order["rank"] = order.groupby("id").cumcount()+1
        for k in (1,2,3):
            top = order[order["rank"]<=k]
            # Set equality is independent of permutations within a ticket.
            masks = np.left_shift(1,top.number.to_numpy(int))
            race[model+str(k)+"Set"] = pd.Series(masks,index=top.index).groupby(top.id).sum()
            race[model+str(k)+"Pay"] = top.groupby("id").yen.sum()*(6//k)
    if race.isna().any().any():
        raise ValueError("incomplete rankings")
    return race


def compare(f,period,model,base,k):
    a,b = model+str(k),base+str(k)
    changed = f[a+"Set"]!=f[b+"Set"]
    paid,ref = f[a+"Pay"],f[b+"Pay"]
    hit,other = paid.gt(0),ref.gt(0)
    if not paid[~changed].equals(ref[~changed]):
        raise ValueError("identical picks with different payouts")
    diff = (paid-ref)/6
    low,high = interval(f.day,diff)
    hit_low,hit_high = interval(f.day,100*(hit.astype(int)-other.astype(int)))
    return dict(period=period,model=model,base=base,k=k,races=len(f),changed=int(changed.sum()),
                modelOnly=int((hit & ~other).sum()),baseOnly=int((other & ~hit).sum()),
                bothOnChanges=int((changed & hit & other).sum()),hits=int(hit.sum()),baseHits=int(other.sum()),
                hitDeltaLow=hit_low,hitDeltaHigh=hit_high,roi=paid.mean()/6,baseROI=ref.mean()/6,
                changedROI=paid[changed].mean()/6,baseChangedROI=ref[changed].mean()/6,
                net=int(paid.sum()-600*len(f)),deltaYen=int((paid-ref).sum()),
                roiDeltaLow=low,roiDeltaHigh=high)


def sensitivity(panel, name):
    changed = panel[panel.prior1Set.ne(panel.market1Set)]
    if changed.empty:
        return []
    prior = changed.prior1Pay
    market = changed.market1Pay
    if (prior.gt(0) & market.gt(0)).any():
        raise ValueError("ambiguous winner")
    rows = []
    for label,paid in (("prior",prior),("market",market),("split",(prior+market)//2)):
        stake = len(changed)*600
        low,high = interval(changed.day,paid/6)
        rows.append(dict(period=name,selection=label,races=len(changed),hits=int(paid.gt(0).sum()),
                         hitPct=100*paid.gt(0).mean(),roi=paid.mean()/6,low=low,high=high,
                         stake=stake,paid=int(paid.sum()),net=int(paid.sum())-stake,
                         largest=int(paid.max()),netWithoutLargest=int(paid.sum()-paid.max())-stake))
    return rows


def report(d,folder):
    f = ranked_outcomes(d)
    history = f[f.day.le("2026-11-28")]
    later = f[f.day.gt("2026-11-28")]
    panels = {str(y):part for y,part in history.groupby("year")}
    panels.update(early=history[history.year<=2024],recent=history[history.year>=2025],
                  pooled=history,prerace=later,matched=later.drop("202609050302"))
    choices,errors,splits = [],[],[]
    for name,panel in panels.items():
        splits.extend(sensitivity(panel,name))
        for model,base in COMPARISONS:
            error = panel[model+"Error"]
            delta = error-panel[base+"Error"]
            low,high = interval(panel.day,delta)
            errors.append(dict(period=name,model=model,base=base,races=len(panel),
                               brier=error.mean(),delta=delta.mean(),low=low,high=high))
            for k in (1,2,3):
                choices.append(compare(panel,name,model,base,k))
    pd.DataFrame(choices).to_csv(folder/"ranking.csv",index=False,float_format="%.6f")
    pd.DataFrame(errors).to_csv(folder/"accuracy.csv",index=False,float_format="%.10f")
    pd.DataFrame(splits).to_csv(folder/"split.csv",index=False,float_format="%.6f")
    for model in ("market","prior","adjusted"):
        f[model+"Horse"] = np.log2(f[model+"1Set"]).astype(int)
    selected = ["day","marketHorse","priorHorse","adjustedHorse","market1Pay","prior1Pay","adjusted1Pay"]
    f.loc[later.index,selected].to_csv(folder/"prerace.csv")
    moved = f.marketHorse.ne(f.priorHorse) | f.marketHorse.ne(f.adjustedHorse)
    paid = f[["market1Pay","prior1Pay","adjusted1Pay"]].gt(0).any(axis=1)
    f.loc[moved & paid,selected].to_csv(folder/"changed_hits.csv")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book","receipts","output","history","report"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    args = parser.parse_args()
    report(build_panel(args),args.report)
