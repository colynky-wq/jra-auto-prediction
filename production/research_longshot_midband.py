"""Audit the previously selected mid-price group and rank all its candidates by year."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from research_longshot_rank_changes import build_panel
from research_longshot_trust import HISTORY_END, conflicts
from research_longshot_trust_attribution import by_band
from research_longshot_win_portfolio import interval


def previous_decisions(panel):
    f = conflicts(panel)
    f["band"] = np.digitize(f.odds, [15, 20, 30])
    decisions = []
    for year in range(2019, 2027):
        first = 2016 if year < 2022 else 2019
        train = f[f.year.between(first, year-1)]
        test = f[f.year.eq(year) & f.band.eq(0)].copy()
        test["selected"] = (test.odds * by_band(train, test)).ge(1)
        decisions.append(test)
    return pd.concat(decisions)


def rank_choices(panel):
    band = panel[panel.odds.between(10, 15, inclusive="left") & panel.year.ge(2019)].copy()
    grouped = band.groupby("id")
    if band.specialist.isna().any() or not np.allclose(grouped.specialist.sum(), grouped.market.sum()):
        raise ValueError("inconsistent band probabilities")
    f = grouped.agg(day=("day","first"), year=("year","first"), countInBand=("id","size"))
    band["prior"] *= grouped.market.transform("sum") / grouped.prior.transform("sum")
    for key in ("prior", "market", "specialist"):
        order = band.sort_values([key, "odds", "number"], ascending=[False,True,True]).copy()
        order["rank"] = order.groupby("id").cumcount()+1
        winner = order[order["rank"].eq(1)].set_index("id")
        f[key+"Horse"] = winner.number
        f[key+"One"] = 6*winner.yen
        if key == "prior":
            f["secondHorse"] = order[order["rank"].eq(2)].set_index("id").number
        double = order[order["rank"].le(2)].groupby("id").yen.sum()
        f[key+"Two"] = (3*double).where(f.countInBand.ge(2))
        f[key+"Error"] = ((order[key]-order.win)**2).groupby(order.id).mean()
    return f


def metrics(f, period, group, rule, paid, reference):
    hit = paid.gt(0)
    other = reference.gt(0)
    low, high = interval(f.day, paid/6)
    hit_lo, hit_hi = interval(f.day, 100*(hit.astype(int)-other.astype(int)))
    roi_lo, roi_hi = interval(f.day, (paid-reference)/6)
    stake = 600*len(f)
    net = int(paid.sum()) - stake
    return dict(period=period, group=group, rule=rule, races=len(f), hits=int(hit.sum()),
                hitPct=100*hit.mean(), stake=stake, paid=int(paid.sum()), net=net,
                roi=paid.mean()/6, roiLow=low, roiHigh=high,
                netWithoutMax=net-int(paid.max()), onlyThis=int((hit & ~other).sum()),
                onlyMarket=int((other & ~hit).sum()), hitDeltaLow=hit_lo, hitDeltaHigh=hit_hi,
                roiDelta=(paid-reference).mean()/6, roiDeltaLow=roi_lo, roiDeltaHigh=roi_hi)


def summarize(f, period, group):
    if f.empty:
        return []
    rows = []
    for method in ("market", "prior", "specialist"):
        for count in ("One", "Two"):
            if count == "Two" and group == "any":
                continue
            ref = f["market"+count]
            paid = f[method+count]
            if ref.isna().any() or paid.isna().any():
                raise ValueError("incomplete bet settlement")
            rows.append(metrics(f, period, group, method+count, paid, ref))
    if group in ("disagree", "selected", "omitted"):
        paid = (f.priorOne+f.marketOne)/2
        rows.append(metrics(f, period, group, "split", paid, f.marketOne))
    return rows


def allocations(f, period):
    if f.empty:
        return []
    first = f.priorOne // 6
    second = f.priorTwo // 3 - first
    if second.isna().any() or second.lt(0).any() or (second.gt(0) & first.gt(0)).any():
        raise ValueError("invalid two-horse payout")
    rows = []
    for units in range(7):
        paid = units*first + (6-units)*second
        annual = (paid-600).groupby(f.year).sum()
        low,high = interval(f.day,paid/6)
        hits = paid.gt(0)
        rows.append(dict(period=period, first=100*units, second=100*(6-units), races=len(f),
                         hits=int(hits.sum()), hitPct=100*hits.mean(),
                         lossOnHit=int((hits & paid.lt(600)).sum()), stake=600*len(f),
                         paid=int(paid.sum()), net=int(annual.sum()), roi=paid.mean()/6,
                         low=low, high=high, netWithoutMax=int(annual.sum()-paid.max()),
                         winningYears=int(annual.gt(0).sum()), years=len(annual),
                         bestYear=int(annual.idxmax()),
                         netWithoutBestYear=int(annual.sum()-annual.max()) if len(annual)>1 else None))
    return rows


def report(panel, folder):
    decisions = previous_decisions(panel)
    f = rank_choices(panel)
    same = f.loc[decisions.index]
    if (not same.priorHorse.eq(decisions.number).all()
            or not same.marketHorse.eq(decisions.otherNumber).all()
            or not same.priorOne.eq(6*decisions.yen).all()
            or not same.marketOne.eq(6*decisions.otherYen).all()):
        raise ValueError("previous decision replay differs")
    f["disagree"] = f.index.isin(decisions.index)
    f["selected"] = f.index.isin(decisions.index[decisions.selected])
    history = f[f.day.le(HISTORY_END)]
    periods = {str(y): part for y,part in history.groupby("year")}
    periods.update(earlier=history[history.year.le(2021)], pooled=history[history.year.ge(2022)],
                   allYears=history, prerace=f[f.day.gt(HISTORY_END)])
    selected = periods["pooled"].loc[lambda frame: frame.selected]
    if len(selected)!=323 or selected.priorOne.sum()!=224520:
        raise ValueError("previous selected panel changed")
    rows, errors, sensitivity, splits = [], [], [], []
    for period, part in periods.items():
        splits.extend(allocations(part[part.disagree], period))
        multiple = part[part.countInBand.ge(2)]
        for label, frame in (("any",part), ("multiple",multiple), ("disagree",part[part.disagree]),
                             ("selected",part[part.selected]), ("omitted",part[part.disagree & ~part.selected])):
            rows.extend(summarize(frame,period,label))
        if multiple.empty:
            continue
        for model in ("market","prior","specialist"):
            delta = multiple[model+"Error"]-multiple.marketError
            lo, hi = interval(multiple.day, delta)
            errors.append(dict(period=period, model=model, races=len(multiple),
                               changed=int(multiple[model+"Horse"].ne(multiple.marketHorse).sum()),
                               brier=multiple[model+"Error"].mean(), delta=delta.mean(), low=lo, high=hi))
    for year in range(2022,2027):
        kept = selected[selected.year.ne(year)]
        sensitivity.append(metrics(kept,str(year),"excludeYear","priorOne",kept.priorOne,kept.marketOne))
    for filename,data in (("comparison",rows),("errors",errors),("exclude_year",sensitivity),("allocations",splits)):
        pd.DataFrame(data).to_csv(folder/(filename+".csv"),index=False,float_format="%.8f")
    columns = ["day","countInBand","priorHorse","marketHorse","specialistHorse",
               "priorOne","marketOne","specialistOne"]
    selected[columns].sort_index().to_csv(folder/"selected.csv")
    changed = f[f.disagree].copy()
    changed["firstPay100"] = changed.priorOne//6
    changed["secondPay100"] = changed.priorTwo//3-changed.firstPay100
    fields = ["day","selected","priorHorse","secondHorse","firstPay100","secondPay100"]
    changed[fields].astype({"secondHorse":int,"firstPay100":int,"secondPay100":int}).sort_index().to_csv(
        folder/"disagreements.csv")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book","receipts","output","history","report"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    args = parser.parse_args()
    report(build_panel(args,first_year=2016,band_limit=15),args.report)
