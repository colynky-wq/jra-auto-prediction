"""Two-stage outsider win model and equal-budget single-win replay."""
import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize, minimize_scalar
from scipy.special import expit, logit

from feature_engine import add_rating

HISTORY_SHA = "33eece367071dbc25fc6505dd6842568db9df31e9e55e41bf399b9c9af8070c8"
MARKET = ["field", "first", "top3", "entropy", "dogs"]
RUNNER = ["rating", "form", "vol", "bad", "front", "distPenalty", "coursePenalty",
          "distCount", "courseCount", "n"]


def prior_features(h, frozen=None):
    h = h.sort_values(["日付", "レースID", "馬番"]).reset_index(drop=True).copy()
    if (h.duplicated(["日付", "馬キー"]).any() or h.duplicated(["レースID", "馬番"]).any()
            or h["馬キー"].isna().any()):
        raise ValueError("ambiguous runner history")
    if frozen is not None:
        if frozen["日付"].min() <= h["日付"].max() or frozen["着順"].notna().any():
            raise ValueError("later entries must be outcome-free")
        if frozen.duplicated(["日付","馬キー"]).any() or frozen["馬キー"].isna().any():
            raise ValueError("ambiguous frozen entries")
        h = pd.concat([h,frozen],ignore_index=True)
    flat = ~h["障害"].fillna(False).astype(bool)
    rank = h["着順"].where(flat & h["着順"].gt(0))
    h["finish"] = ((rank-1)/(h["頭数"]-1)).clip(0, 1)
    h["early"] = (h["初角"]/h["頭数"]).le(.25).astype(float).where(flat & h["初角"].gt(0))
    # Exclude jumps from rating updates but retain their place in the last five starts.
    rated = h[["レースID","馬キー"]].assign(着順=rank)
    h["rating"] = add_rating(rated)["能力点数"]
    # Separate later dates to keep earlier replay rows out of the lag features.
    if frozen is None:
        return form_features(h)
    past = h.iloc[:-len(frozen)]
    parts = [form_features(past.copy())]
    prior = past[past["馬キー"].isin(frozen["馬キー"])]
    for _,target in h.iloc[-len(frozen):].groupby("日付"):
        joined = pd.concat([prior,target],ignore_index=True)
        parts.append(form_features(joined).tail(len(target)))
    return pd.concat(parts,ignore_index=True)


def form_features(h):
    grouped = h.groupby("馬キー", sort=False)
    past = pd.concat([grouped["finish"].shift(i) for i in range(1,6)], axis=1)
    early = pd.concat([grouped["early"].shift(i) for i in range(1,6)], axis=1)
    h["n"] = past.count(axis=1)
    h["form"] = (past.sum(axis=1)+1)/(h.n+2)
    h["vol"] = past.std(axis=1).where(h.n.ge(3))
    h["bad"] = (past.gt(.75).sum(axis=1)+.5)/(h.n+2)
    h["front"] = (early.sum(axis=1)+.5)/(early.count(axis=1)+2)
    keys = [h["馬キー"],h["芝ダ"],h["距離"]//200]
    for key in ("dist","course"):
        if key == "course":
            keys.append(h["レースID"].astype(str).str[4:6])
        observed = h.finish.notna().astype(int)
        count = observed.groupby(keys).cumsum()-observed
        values = h.finish.fillna(0)
        total = values.groupby(keys).cumsum()-values
        h[key+"Count"] = count
        h[key+"Penalty"] = (total+3*h.form)/(count+3)-h.form
    return h


def race_features(h, start=2018):
    rid = h["レースID"]
    count = rid.groupby(rid).transform("size")
    valid = (~h["障害"].fillna(False).astype(bool) & h["頭数"].eq(count) & count.ge(8)
             & h["着順"].gt(0) & h["単勝オッズ"].ge(1) & h["人気"].notna())
    replay = h["日付"].gt("2026-11-28")
    eligible = (valid.groupby(rid).transform("all") & h["着順"].eq(1).groupby(rid).transform("sum").eq(1)
                & h["人気"].le(3).groupby(rid).transform("any"))
    h = h.loc[(eligible | (replay & count.ge(8))) & h["日付"].dt.year.ge(start)].copy()
    h["id"] = h["レースID"].astype(str)
    h["dog"] = h["人気"].ge(6) & h["単勝オッズ"].ge(10)
    h["win"] = h["着順"].eq(1).astype(int)
    inv = 1/h["単勝オッズ"]
    h["market"] = inv/inv.groupby(h.id).transform("sum")
    h["entropy"] = -h.market*np.log(h.market)
    h["missing"] = h.n.lt(3)
    g = h.groupby("id",sort=False)
    h["near"] = h.rating.ge(g.rating.transform("max")-50)
    r = g.agg(day=("日付","first"),field=("id","size"),first=("market","max"),
              entropy=("entropy","sum"),dogs=("dog","sum"),pressure=("front","mean"),
              spread=("rating","std"))
    r = r[r.dogs.gt(0)].copy()
    r["top3"] = h.sort_values("market",ascending=False).groupby("id").head(3).groupby("id").market.sum()
    fav = h[h["人気"].le(3)].groupby("id")
    d = h[h.dog].groupby("id")
    r["y"] = d.win.sum()
    r["raw"] = d.market.sum()
    r.loc[r.day.gt("2026-11-28"),"y"] = np.nan
    for key in ["vol","bad","missing","distPenalty","coursePenalty","distCount","courseCount"]:
        r["fav_"+key] = fav[key].mean()
    r["ability"] = d.rating.max()-g.rating.mean()
    r["advantage"] = g.form.mean()-d.form.min()
    r["missing"] = d.missing.mean()
    r["favPressure"] = r.pressure*fav.front.mean()
    r["closer"] = r.pressure*(1-d.front.min())
    best = h[h.dog].sort_values("rating",ascending=False).groupby("id").head(3)
    r["gap"] = fav.rating.mean()-best.groupby("id").rating.mean()
    r["near"] = d.near.mean()
    for a,b in (("fav_vol","ability"),("fav_distPenalty","advantage"),
                ("favPressure","closer"),("gap","fav_vol")):
        r[a+"_"+b] = r[a]*r[b]
    return h[h.id.isin(r.index)].copy(),r


def standardize(frame, train, columns):
    x = frame[columns].to_numpy(float)
    center = np.nanmedian(x[train],axis=0)
    x = np.where(np.isfinite(x),x,center)-center
    return x/np.maximum(x[train].std(axis=0),1e-6)


def fit(loss, size):
    result = minimize(loss,np.zeros(size),jac=True,method="L-BFGS-B")
    if not result.success:
        raise ValueError(result.message)
    return result.x


def probability_models(h,r, cutoff=2023):
    train = r.day.dt.year.le(cutoff).to_numpy()
    y = r.y.to_numpy()[train]
    def calibrated(power):
        mass = h.market**power
        p = mass/mass.groupby(h.id).transform("sum")
        return p[h.dog].groupby(h.id).sum().reindex(r.index).to_numpy()
    def objective(power):
        q = calibrated(power)[train]
        return -np.mean(y*np.log(q)+(1-y)*np.log1p(-q))
    power = minimize_scalar(objective,bounds=(.5,2),method="bounded").x
    offset = logit(np.clip(calibrated(power),1e-6,1-1e-6))
    full = [c for c in r.columns if c not in ("day","y","raw")]
    for name,columns in (("base",MARKET),("full",full)):
        matrix = np.column_stack([np.ones(len(r)),standardize(r,train,columns)])
        x = matrix[train]
        def loss(w):
            score = offset[train]+x@w
            penalty = np.r_[0,10*w[1:]]
            value = np.logaddexp(0,score).sum()-y@score+.5*w@penalty
            return value,x.T@(expit(score)-y)+penalty
        r[name] = expit(offset+matrix@fit(loss,matrix.shape[1]))
    if cutoff != 2023:
        return
    delta = r.full-r.base
    threshold = delta[r.day.dt.year.eq(2024)].quantile(.8)
    r["high"] = delta.ge(threshold)
    print("power, threshold", power, threshold)


def rank_dogs(h,r, cutoff=2023, *, extra=(), export=None):
    d = h[h.dog].copy()
    train = d.id.isin(r.index[r.day.dt.year.le(cutoff) & r.y.eq(1)]).to_numpy()
    d["price"] = np.log(d.market)
    x = standardize(d,train,["price"]+RUNNER+list(extra))
    group,ids = pd.factorize(d.id)
    def probabilities(scores):
        peaks = np.full(len(ids),-np.inf)
        np.maximum.at(peaks,group,scores)
        mass = np.exp(scores-peaks[group])
        return mass/np.bincount(group,weights=mass)[group]
    y = d.win.to_numpy()
    def loss(w):
        p = probabilities(x@w)
        return (-y[train]@np.log(p[train])+5*(w@w),
                x[train].T@(p[train]-y[train])+10*w)
    w = fit(loss,x.shape[1])
    if export is not None:
        columns = ["price"]+RUNNER+list(extra)
        values = d[columns].to_numpy(float)[train]
        center = np.nanmedian(values,axis=0)
        sd = np.maximum(np.where(np.isfinite(values),values,center).std(axis=0),1e-6)
        export.update(columns=columns,center=center.tolist(),scale=sd.tolist(),weight=w.tolist())
    d["conditional"] = probabilities(x@w)
    d["ai"] = d.conditional*d.id.map(r.full)
    d["odds"] = d["単勝オッズ"]
    d["number"] = d["馬番"]
    d["yen"] = (100*d.odds*d.win).round().astype(int)
    return d


def cards(d,r):
    frame = r[r.dogs.ge(3)].copy()
    for name,sort in (("market","market"),("model","ai")):
        order = d.sort_values([sort,"odds","number"],ascending=[False,True,True]).copy()
        order["rank"] = order.groupby("id").cumcount()+1
        for i in (1,2,3):
            ticket = order[order["rank"].eq(i)].set_index("id").reindex(frame.index)
            frame[f"{name}Horse{i}"] = ticket.number
            frame[f"{name}Pay{i}"] = ticket.yen
            if name == "model":
                frame[f"ev{i}"] = ticket.odds*ticket.ai
    frame["positive"] = frame[["ev1","ev2","ev3"]].mean(axis=1).ge(1)
    if frame.filter(regex="Pay|Horse|ev[123]").isna().any().any():
        raise ValueError("incomplete tickets")
    return frame


def interval(days,values):
    daily = pd.DataFrame({"day":np.asarray(days),"x":np.asarray(values)}).groupby("day").x.agg(["sum","size"])
    if len(daily)<20:
        return np.nan,np.nan
    idx = np.random.default_rng(20261212).integers(len(daily),size=(3000,len(daily)))
    return np.quantile(daily["sum"].to_numpy()[idx].sum(1)/daily["size"].to_numpy()[idx].sum(1),[.025,.975])


def summary(frame,period,rule):
    rows = []
    for name in ("market","model"):
        for n in (1,2,3):
            returns = frame[[f"{name}Pay{i}" for i in range(1,n+1)]].sum(axis=1)*(6//n)
            if not len(returns):
                continue
            hits = returns.gt(0)
            stake = 600*len(frame)
            paid = int(returns.sum())
            lo,hi = interval(frame.day,returns/6)
            rows.append(dict(period=period,rule=rule,order=name,horses=n,races=len(frame),
                             hits=int(hits.sum()),hitPct=100*hits.mean(),hitLoss=int((hits & returns.lt(600)).sum()),
                             stake=stake,paid=paid,net=paid-stake,returnPct=100*paid/stake,
                             lower95=lo,upper95=hi,withoutMaxPct=100*(paid-returns.max())/stake))
    return rows


def attribution(d, r):
    # Predict all candidate probabilities by multiplying group mass by conditional share.
    panel = d[d["日付"].dt.year.isin([2025,2026])].copy()
    panel["oddsShare"] = panel.market/panel.id.map(r.raw)
    rows = []
    for year,group in panel.groupby(panel["日付"].dt.year):
        truth = group.win
        ref = ((truth-group.market)**2).groupby(group.id).mean()
        for total in ("raw","base","full"):
            for share in ("oddsShare","conditional"):
                p = group[share]*group.id.map(r[total])
                if not np.allclose(p.groupby(group.id).sum().reindex(ref.index),r.loc[ref.index,total]):
                    raise ValueError("conditional probabilities do not sum to target")
                errors = ((truth-p)**2).groupby(group.id).mean()
                low,high = interval(r.loc[ref.index,"day"],errors-ref)
                rows.append(dict(year=year,groupMass=total,horseShare=share,brier=errors.mean(),
                                 delta=(errors-ref).mean(),lower95=low,upper95=high))
    return pd.DataFrame(rows)


def earlier_years(features,out):
    # Exploratory walk-forward stress test. The original experiment used these years in fitting.
    horses,races = race_features(features, start=2015)
    rows = []
    for year in range(2019,2024):
        r = races[races.day.dt.year.le(year)].copy()
        h = horses[horses.id.isin(r.index)]
        probability_models(h,r,year-1)
        d = rank_dogs(h,r,year-1)
        f = cards(d,r)
        selected = f[f.positive & f.day.dt.year.eq(year)]
        for order in ("model","market"):
            paid = selected[[order+"Pay1",order+"Pay2",order+"Pay3"]].to_numpy()
            for units in [(6,0,0),(0,3,3),(2,2,2)]:
                returns = paid@units
                rows.append(dict(year=year,order=order,units=str(units),races=len(returns),
                                 hits=int((returns>0).sum()),stake=len(returns)*600,paid=int(returns.sum()),
                                 net=int(returns.sum()-len(returns)*600),returnPct=returns.mean()/6))
    pd.DataFrame(rows).to_csv(out/"earlier.csv",index=False,float_format="%.5f")


def evaluate(h,out):
    features = prior_features(h)
    earlier_years(features,out)
    h,r = race_features(features)
    probability_models(h,r)
    d = rank_dogs(h,r)
    attribution(d,r).to_csv(out/"attribution.csv",index=False,float_format="%.10f")
    f = cards(d,r)
    # Post-hoc check. The positive-EV rule does not use the 2024 residual threshold.
    comparison = []
    for year in (2024,2025,2026):
        group = f[f.positive & f.day.dt.year.eq(year)]
        for order in ("model","market"):
            returns = 3*(group[order+"Pay2"]+group[order+"Pay3"])
            stake = 600*len(group)
            low,high = interval(group.day,returns/6)
            comparison.append(dict(year=year,order=order,races=len(group),hits=int(returns.gt(0).sum()),
                                   stake=stake,paid=int(returns.sum()),net=int(returns.sum())-stake,
                                   returnPct=returns.mean()/6,lower95=low,upper95=high,
                                   maxPaid=int(returns.max()),netWithoutMax=int(returns.sum()-returns.max())-stake))
    pd.DataFrame(comparison).to_csv(out/"rank23_check.csv",index=False,float_format="%.5f")
    metrics,rows = [],[]
    for year in (2025,2026):
        panel = r[r.day.dt.year.eq(year)]
        for key in ("raw","base","full"):
            p = panel[key]
            error = (p-panel.y)**2
            lo,hi = interval(panel.day,error-(panel.base-panel.y)**2)
            loss = -np.mean(panel.y*np.log(p)+(1-panel.y)*np.log1p(-p))
            metrics.append(dict(year=year,model=key,races=len(panel),brier=error.mean(),
                                logLoss=loss,deltaLower=lo,deltaUpper=hi))
        test = f[f.day.dt.year.eq(year)]
        for rule,group in (("all",test),("high",test[test.high]),("positive",test[test.positive])):
            print(year,rule,len(group),group.y.sum(),group[["raw","base","full","y"]].mean().to_dict())
            rows.extend(summary(group,year,rule))
    pd.DataFrame(metrics).to_csv(out/"accuracy.csv",index=False,float_format="%.8f")
    pd.DataFrame(rows).to_csv(out/"simulation.csv",index=False,float_format="%.5f")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=HISTORY_SHA:
        raise ValueError("historical sample changed")
    evaluate(pd.read_parquet(args.history),args.output)
