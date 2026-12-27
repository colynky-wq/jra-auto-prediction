"""Evaluate a 100 yen shift between two win bets at a fixed 600 yen total."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

END = pd.Timestamp("2026-11-28")
FAV = ["fav_vol", "fav_bad", "fav_distPenalty", "fav_coursePenalty"]
BASE = ["offset", "priorRatio", "adjustedRatio", "bandRatio", "disagree", "sizeBand", "mass"]
RULES = ["solo", "always", "conditional", "noFav", "close", "unstable"]


def pairs(d):
    if (d.duplicated(["id", "number"]).any() or d.odds.lt(10).any()
            or not d.win.eq(d.yen.gt(0)).all() or d.groupby("id").win.sum().gt(1).any()):
        raise ValueError("invalid panel")
    ordered = d.sort_values(["prior", "odds", "number"], ascending=[False, True, True])
    band = ordered[ordered.odds.lt(15)].copy()
    band["pos"] = band.groupby("id").cumcount()
    b = band[band.pos.eq(1)].set_index("id")
    a = band[band.pos.eq(0)].set_index("id").loc[b.index]
    market = d.sort_values(["market", "odds", "number"], ascending=[False, True, True])
    first = ordered.drop_duplicates("id").set_index("id").number.loc[a.index]
    favorite = market.drop_duplicates("id").set_index("id").number.loc[a.index]
    f = a[["day", "year"]].copy()
    f["disagree"] = first.eq(a.number) & first.ne(favorite)
    f["mass"] = d.groupby("id").market.sum()
    f["sizeBand"] = band.groupby("id").size()
    f["offset"] = np.log(a.odds/b.odds)
    for key, col in [("prior", "priorRatio"), ("adjusted", "adjustedRatio"), ("specialist", "bandRatio")]:
        f[col] = np.log(b[key]/a[key])
    for side, horse in [("first", a), ("second", b)]:
        f[side+"Horse"] = horse.number
        f[side+"Pay"] = horse.yen
    if not np.isfinite(f[BASE].to_numpy(float)).all():
        raise ValueError("nonfinite inputs")
    return f.sort_index()


def standard(train, test, cols):
    x, z = [frame[cols].to_numpy(float) for frame in (train, test)]
    mid = np.nanmedian(x, axis=0)
    mid = np.where(np.isfinite(mid), mid, 0.)
    x, z = [np.where(np.isfinite(v), v, mid) for v in (x, z)]
    mean, sd = x.mean(axis=0), np.maximum(x.std(axis=0), 1e-7)
    return (x-mean)/sd, (z-mean)/sd


def predict(train, test, cols):
    if train.day.max() >= test.day.min():
        raise ValueError("overlap")
    x, z = standard(train, test, cols)
    x = np.column_stack([np.ones(len(x)), x])
    y = train.secondPay.gt(0).to_numpy(float)
    offset = train.offset.to_numpy()

    def objective(w):
        logit = offset + x @ w
        pen = np.r_[0., 50*w[1:]]
        return (np.logaddexp(0, logit).sum()-y@logit + .5*w@pen,
                x.T@(expit(logit)-y)+pen)

    result = minimize(objective, np.zeros(x.shape[1]), jac=True, method="L-BFGS-B")
    if not result.success:
        raise RuntimeError(result.message)
    w = result.x
    return w[0] + z @ w[1:]


def decisions(f):
    parts = []
    for year in range(2019, 2027):
        before = f[f.year.lt(year)]
        train = before[(before.firstPay + before.secondPay).gt(0)]
        test = f[f.year.eq(year) & f.disagree].copy()
        test["trainN"] = len(train)
        test["solo"], test["always"] = False, True
        test["marketP"] = expit(test.offset)
        for rule, cols in [("conditional", BASE+FAV), ("noFav", BASE)]:
            shift = predict(train, test, cols)
            test[rule+"P"] = expit(test.offset+shift)
            # EV2 >= EV1 iff the predicted log price correction is nonnegative.
            test[rule] = shift >= 0
        test["close"] = test.priorRatio.ge(np.log(.9))
        x, z = standard(before, test, FAV)
        test["unstable"] = z.mean(axis=1) > np.median(x.mean(axis=1))
        parts.append(test)
    return pd.concat(parts).sort_values(["day","id"])


def sample_ci(days, matrix):
    group = pd.DataFrame(matrix).groupby(np.asarray(days))
    size = group.size().to_numpy()
    if len(size)<20:
        return np.full((2, matrix.shape[1]), np.nan)
    idx = np.random.default_rng(20261212).integers(len(size), size=(3000,len(size)))
    denom = size[idx].sum(1)
    return np.column_stack([np.quantile(col[idx].sum(1)/denom,[.025,.975])
                            for col in group.sum().to_numpy().T])


def summarize(f, period):
    x, y = f.firstPay, f.secondPay
    rows = []
    for rule in RULES:
        flag = f[rule]
        change = (y-x)*flag
        paid = 6*x + change
        extra = flag & y.gt(0)
        annual = change.groupby(f.year).sum()
        random = flag.groupby(f.year).transform("mean")
        random_change = random*(y-x)
        sample = np.column_stack([paid/6, change/6, extra*100, (change-random_change)/6])
        lo, hi = sample_ci(f.day, sample)
        rows.append(dict(period=period, rule=rule, races=len(f), add=int(flag.sum()),
                         hits=int(paid.gt(0).sum()), hitPct=100*paid.gt(0).mean(),
                         net=int(paid.sum()-600*len(f)), roi=paid.mean()/6,
                         roiLo=lo[0], roiHi=hi[0], extraHits=int(extra.sum()),
                         extraPaid=int(y[flag].sum()), forgone=int(x[flag].sum()),
                         netChange=int(change.sum()), deltaPP=change.mean()/6, lo=lo[1], hi=hi[1],
                         hitLo=lo[2], hitHi=hi[2], gainYears=int(annual.gt(0).sum()),
                         randomExtra=(random*y.gt(0)).sum(), randomNetChange=random_change.sum(),
                         vsRandomPP=(change-random_change).mean()/6, randLo=lo[3], randHi=hi[3]))
    return rows


def scores(f, period):
    observed = f[(f.firstPay+f.secondPay).gt(0)]
    if observed.empty:
        return []
    y = observed.secondPay.gt(0).astype(int)
    rows = []
    for model in ["market", "conditional", "noFav"]:
        p = observed[model+"P"]
        delta = (y-p)**2-(y-observed.marketP)**2
        lo, hi = sample_ci(observed.day, delta.to_numpy()[:,None])
        rows.append(dict(period=period, model=model, n=len(y), wins2=y.sum(), mean=p.mean(),
                         brier=((y-p)**2).mean(), delta=delta.mean(), low=lo[0], high=hi[0]))
    return rows


def check_close(f, period):
    """Randomly reallocate the same number of additions within each year."""
    rng = np.random.default_rng(20261212)
    shift = np.zeros(20000, dtype=int)
    hit = np.zeros_like(shift)
    for _, g in f.groupby("year"):
        k = int(g.close.sum())
        pay = (g.secondPay-g.firstPay).to_numpy()
        extra = g.secondPay.gt(0).to_numpy()
        for start in range(0, len(shift), 500):
            ix = rng.random((500,len(g))).argsort(axis=1)[:,:k]
            shift[start:start+500] += pay[ix].sum(axis=1)
            hit[start:start+500] += extra[ix].sum(axis=1)
    actual = int((f.secondPay-f.firstPay)[f.close].sum())
    hits = int(f.secondPay[f.close].gt(0).sum())
    return dict(period=period, races=len(f), add=int(f.close.sum()),
                extra=hits, randomExtra=hit.mean(), netChange=actual, randomNet=shift.mean(),
                pNet=(1+(shift>=actual).sum())/(1+len(shift)),
                pHits=(1+(hit>=hits).sum())/(1+len(hit)),
                changeP025=np.quantile(shift,.025), changeP975=np.quantile(shift,.975))


def report(d, favorites, reference, folder):
    pool = pairs(d)
    later = pool[pool.day.gt(END) & pool.disagree].copy()
    later["close"] = later.priorRatio.ge(np.log(.9))
    later["ratio"] = np.exp(later.priorRatio)
    f = pool[pool.day.le(END)]
    if not f.index.isin(favorites.index).all():
        raise ValueError("missing race context")
    f = f.join(favorites[FAV], validate="one_to_one")
    history = decisions(f)
    old = pd.read_csv(reference, dtype={"id":str}, parse_dates=["day"]).set_index("id")
    for key, value in [("firstHorse","priorHorse"), ("secondHorse","secondHorse"),
                       ("firstPay","firstPay100"), ("secondPay","secondPay100"), ("day","day")]:
        if not history[key].sort_index().eq(old.loc[old.day.le(END),value].sort_index()).all():
            raise ValueError("previous replay changed")
    if len(history)!=819 or history.index.has_duplicates:
        raise ValueError("incorrect cohort")
    windows = dict(allYears=history, earlier=history[history.year.le(2021)], recent=history[history.year.ge(2022)])
    windows.update({str(yr):g for yr,g in history.groupby("year")})
    cases = [check_close(windows[t], t) for t in ["allYears", "earlier", "recent"]]
    rows, errors = [], []
    for period, part in windows.items():
        rows.extend(summarize(part,period))
        errors.extend(scores(part,period))
    folder.mkdir(exist_ok=True, parents=True)
    later[["day","firstHorse","secondHorse","firstPay","secondPay","ratio","close"]].to_csv(
        folder/"prerace.csv", float_format="%.8f")
    for name, frame in [("summary", pd.DataFrame(rows)), ("probability",pd.DataFrame(errors)),
                        ("random",pd.DataFrame(cases))]:
        frame.to_csv(folder/(name+".csv"),index=False,float_format="%.8f")
    keys = ["day","firstHorse","secondHorse","firstPay","secondPay","trainN","marketP",
            "conditionalP","noFavP",*RULES[2:]]
    history[keys].to_csv(folder/"decisions.csv",float_format="%.8f")


if __name__ == "__main__":
    from research_longshot_rank_changes import build_panel
    from research_longshot_win_portfolio import prior_features, race_features
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book", "receipts", "output", "history", "report", "reference"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    args = parser.parse_args()
    panel = build_panel(args,first_year=2016,band_limit=15)
    _, context = race_features(prior_features(pd.read_parquet(args.history)),start=2016)
    report(panel, context, args.reference, args.report)
