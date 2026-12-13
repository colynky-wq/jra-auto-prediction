"""Ablate venue and distance changes and projected pace for outsider win rankings."""
import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from research_longshot_win_portfolio import HISTORY_SHA, prior_features, race_features, rank_dogs
from review_longshot_win_portfolio import frozen_inputs
from research_longshot_second import sample_ci

END = pd.Timestamp("2026-11-28")
CHANGE = ["shorten","extend","switch","travel","newDistanceForm","newVenueForm",
          "shortenFront","extendFront","surfaceForm"]
PACE = ["lead","leadAlone","crowdedFront","kick","kickCrowd","closer"]
MODELS = {"prior":[], "change":CHANGE, "pace":PACE, "both":CHANGE+PACE}


def features(h):
    """Do not let replay horses enter the history of any other replay date."""
    past = h["日付"].le(END)
    a = h.loc[past].copy()
    if (not a["日付"].is_monotonic_increasing or h.duplicated(["馬キー","日付"]).any()
            or not h.index.equals(pd.RangeIndex(len(h))) or not past.iloc[:len(a)].all()):
        raise ValueError("expected historical rows then later entries")
    flat = ~a["障害"].fillna(False).astype(bool)
    lead = a["初角"].eq(1).astype(float).where(flat & a["初角"].gt(0))
    last = a["上がり3F"].where(flat & a["上がり3F"].gt(0)).groupby(a["レースID"])
    kick = 1-(last.rank()-1)/(last.transform("count")-1).replace(0,np.nan)
    hist = pd.DataFrame(dict(distance=a["距離"].where(flat),surface=a["芝ダ"].where(flat),
                             venue=a["レースID"].astype(str).str[4:6].where(flat),lead=lead,kick=kick))
    g = hist.groupby(a["馬キー"],sort=False)
    latest = ~a["馬キー"].duplicated(keep="last")
    target = h.loc[~past,"馬キー"]

    def lag(i):
        old = g.shift(i)
        current = (hist if i==1 else g.shift(i-1)).loc[latest].copy()
        current.index = a.loc[latest,"馬キー"]
        return pd.concat([old,current.reindex(target)],ignore_index=True)

    prev = lag(1)
    shifts = [prev[["lead","kick"]]] + [lag(i)[["lead","kick"]] for i in range(2,6)]
    v = h.copy()
    for name, center in [("lead",.08),("kick",.5)]:
        x = pd.concat([f[name] for f in shifts],axis=1)
        v[name] = (x.sum(axis=1)+2*center)/(x.count(axis=1)+2)
    delta = ((v["距離"]-prev.distance)/400).fillna(0).clip(-3,3)
    v["shorten"] = (-delta).clip(lower=0)
    v["extend"] = delta.clip(lower=0)
    v["switch"] = (prev.surface.notna() & prev.surface.ne(v["芝ダ"])).astype(float)
    v["travel"] = (prev.venue.notna() & prev.venue.ne(v["レースID"].astype(str).str[4:6])).astype(float)
    v["newDistanceForm"] = delta.abs()*v.distPenalty
    v["newVenueForm"] = v.travel*v.coursePenalty
    v["shortenFront"] = v.shorten*v.front
    v["extendFront"] = v.extend*v.front
    v["surfaceForm"] = v["switch"]*v.form
    races = v.groupby("レースID")
    other = races.front.transform("sum")-v.front
    v["leadAlone"] = v.lead*np.exp(-(races.lead.transform("sum")-v.lead))
    v["crowdedFront"] = v.front*other
    v["kickCrowd"] = (v.kick-.5)*other
    v["closer"] = (1-v.front)*(v.kick-.5)
    return v


def predictions(h, settled, races):
    horses, r = race_features(features(h),start=2015)
    r["full"] = r.raw
    dogs = horses[horses.dog].copy()
    dogs["year"] = dogs["日付"].dt.year
    panels = []
    for year in range(2019,2027):
        sample = dogs[dogs.year.le(year)]
        test = sample[sample.year.eq(year) & sample.id.map(r.dogs).ge(3)]
        f = test[["id","日付","year","馬番","単勝オッズ","win","market"]].copy()
        f.columns = ["id","day","year","number","odds","win","market"]
        for model, cols in MODELS.items():
            fitted = rank_dogs(sample,r,year-1,extra=cols)
            f[model] = fitted.loc[test.index,"ai"]
            if not np.allclose(f.groupby("id")[model].sum(), r.raw.reindex(sorted(test.id.unique()))):
                raise ValueError("invalid probability total")
        panels.append(f)
    d = pd.concat(panels, ignore_index=True)
    d["yen"] = (100*d.odds*d.win).round().astype(int)
    later = d.day.gt(END)
    if set(d.loc[later,"id"])!=set(races.index[races.dogs.ge(3)]) or d.loc[later,"id"].nunique()!=77:
        raise ValueError("replay mismatch")
    keys = pd.MultiIndex.from_frame(d.loc[later,["id","number"]])
    d.loc[later,"yen"] = settled.set_index(["id","number"]).yen.loc[keys].to_numpy()
    d.loc[later,"win"] = d.loc[later,"yen"].gt(0).astype(int)
    if not d.loc[later,"win"].eq(d.loc[later,"number"].eq(d.loc[later,"id"].map(races.winner))).all():
        raise ValueError("replay outcome mismatch")
    return d


def picks(d):
    f = d.groupby("id").agg(day=("day","first"),year=("year","first"))
    for name in ["market",*MODELS]:
        ordered = d.sort_values([name,"odds","number"],ascending=[False,True,True])
        top = ordered.drop_duplicates("id").set_index("id")
        f[name+"Horse"] = top.number
        f[name+"Pay"] = 6*top.yen
        f[name+"Error"] = ((d[name]-d.win)**2).groupby(d.id).mean()
        f[name+"Select"] = top.odds.lt(15) & top.number.ne(f.marketHorse)
        band = ordered[ordered.odds.lt(15)].copy()
        band["pos"] = band.groupby("id").cumcount()
        first,second = (band[band.pos.eq(i)].set_index("id") for i in [0,1])
        f[name+"Band"] = first.number
        f[name+"Second"] = second.number
        f[name+"One"] = 6*first.yen
        f[name+"Two"] = 5*first.yen+second.yen
        eligible = f[name+"Select"]
        if f.loc[eligible,name+"Two"].isna().any() or not f.loc[eligible,name+"Band"].eq(
                f.loc[eligible,name+"Horse"]).all():
            raise ValueError("incomplete band")
    return f


def paired(f, period, model, method):
    if f.empty:
        return None
    paid, ref = f[model+method], f["prior"+method]
    if paid.isna().any() or ref.isna().any():
        raise ValueError("unknown payout")
    hit, old = paid.gt(0), ref.gt(0)
    diff = (paid-ref)/6
    gap = 100*(hit.astype(int)-old.astype(int))
    error = f[model+"Error"] - f.priorError
    lo, hi = sample_ci(f.day,np.column_stack([diff,gap,error,paid/6]))
    key = "Horse" if method=="Pay" else "Band"
    changed = f[model+key].ne(f["prior"+key])
    if method=="Two":
        changed |= f[model+"Second"].ne(f.priorSecond)
    out = dict(period=period,method=method,model=model,races=len(f),changed=int(changed.sum()),
               hits=int(hit.sum()),hitPct=100*hit.mean(),roi=paid.mean()/6,net=int(paid.sum()-600*len(f)),
               roiLo=lo[3],roiHi=hi[3],gained=int((hit&~old).sum()),lost=int((old&~hit).sum()),
               hitDelta=gap.mean(),hitLo=lo[1],hitHi=hi[1],roiDelta=diff.mean(),lo=lo[0],hi=hi[0])
    if method=="Pay":
        out.update(brier=f[model+"Error"].mean(),delta=error.mean(),errorLo=lo[2],errorHi=hi[2])
    return out


def selection(f,period,model,method):
    old,new = f.priorSelect, f[model+"Select"]
    for group, mask, m in [("own",new,model),("shared",old&new,model),
                           ("sharedPrior",old&new,"prior"),("added",new&~old,model),
                           ("removed",old&~new,"prior")]:
        paid = f.loc[mask,m+method]
        if paid.empty:
            continue
        if paid.isna().any():
            raise ValueError("missing payout")
        yield dict(period=period,model=model,method=method,group=group,races=len(paid),
                   hits=int(paid.gt(0).sum()),hitPct=100*paid.gt(0).mean(),roi=paid.mean()/6,
                   net=int(paid.sum()-600*len(paid)))


def allocation_audit(hist, folder):
    """Descriptive breakdown after the primary comparison. No new selection rule."""
    g = hist[hist.priorSelect].copy()
    swap = g.priorBand.eq(g.paceSecond) & g.priorSecond.eq(g.paceBand)
    same = g.priorBand.eq(g.paceBand) & g.priorSecond.eq(g.paceSecond)
    g["kind"] = np.select([same,swap],["same","swapped"],default="replaced")
    g["diff"] = g.paceTwo-g.priorTwo
    rows = []
    for window, part in [("allYears",g),("earlier",g[g.year.le(2021)]),("recent",g[g.year.ge(2022)]),
                         *[(str(year),x) for year,x in g.groupby("year")]]:
        for key, m in part.groupby("kind"):
            rows.append(dict(period=window,kind=key,races=len(m),priorHits=int(m.priorTwo.gt(0).sum()),
                             paceHits=int(m.paceTwo.gt(0).sum()),gain=int(m["diff"].gt(0).sum()),
                             loss=int(m["diff"].lt(0).sum()),netChange=int(m["diff"].sum())))
    pd.DataFrame(rows).to_csv(folder/"breakdown.csv",index=False)
    cols = ["day","kind","priorBand","priorSecond","paceBand","paceSecond","priorTwo","paceTwo","diff"]
    g[cols].to_csv(folder/"pace_ledger.csv",float_format="%.0f")


def report(d,folder,reference):
    f = picks(d)
    old = pd.read_csv(reference,dtype={"id":str},index_col="id").sort_index()
    pick = f[f.priorSelect].sort_index()
    if (not pick.index.equals(old.index) or not pick.priorBand.eq(old.priorHorse).all()
            or not pick.priorSecond.eq(old.secondHorse).all()
            or not pick.priorTwo.eq(5*old.firstPay100+old.secondPay100).all()):
        raise ValueError("previous selections changed")
    hist, replay = f[f.day.le(END)], f[f.day.gt(END)]
    if (len(hist),hist.priorPay.gt(0).sum(),hist.priorSelect.sum(),len(replay))!=(23461,1198,819,77):
        raise ValueError("history mismatch")
    periods = dict(allYears=hist,earlier=hist[hist.year.le(2021)],recent=hist[hist.year.ge(2022)],prerace=replay)
    periods.update({str(y):g for y,g in hist.groupby("year")})
    overall, fixed, selected = [], [], []
    for period,part in periods.items():
        for model in ["market",*MODELS]:
            overall.append(paired(part,period,model,"Pay"))
            for method in ("One","Two"):
                fixed.append(paired(part[part.priorSelect],period,model,method))
                if model!="market":
                    selected.extend(selection(part,period,model,method))
    folder.mkdir(exist_ok=True,parents=True)
    allocation_audit(hist,folder)
    for name,rows in [("overall",overall),("fixed",fixed),("selection",selected)]:
        pd.DataFrame(rows).to_csv(folder/(name+".csv"),float_format="%.10f",index=False)
    changes = hist.priorHorse.ne(hist.bothHorse) & hist[["priorPay","bothPay"]].gt(0).any(axis=1)
    keys = ["day","priorHorse","bothHorse","priorPay","bothPay","priorSelect","bothSelect"]
    hist.loc[changes,keys].to_csv(folder/"changed_hits.csv")
    replay[keys].to_csv(folder/"replay.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book","receipts","output","history","report","reference"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    args = parser.parse_args()
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=HISTORY_SHA:
        raise ValueError("history changed")
    settled,races,entries = frozen_inputs(args)
    h = prior_features(pd.read_parquet(args.history), entries)
    report(predictions(h,settled,races),args.report,args.reference)
