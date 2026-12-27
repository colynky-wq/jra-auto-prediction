"""Offline win price training and outcome-free T-10 decisions for the 2026 study."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.special import softmax

from all_bet_forward import write_first
from formal_portfolio_capture import JST, digest, load, stamp, window
from review_longshot_win_portfolio import verified_fresh_win_odds, frozen_inputs, read
from research_longshot_win_portfolio import HISTORY_SHA, prior_features, race_features, rank_dogs
from research_longshot_value import (ROOT, build_panel, entrants, predict, calibrate, design,
                                     market, target, save)
from research_longshot_reversal import classify

FOLDER = ROOT/"longshot_forward_20261213"
MODEL = FOLDER/"win_model.json"


def price_x(f):
    count = f.groupby("id").odds.transform("size")
    top = f.groupby("id").odds.transform("min")
    return np.column_stack([np.log(f.odds),f.popularity/count,count,1/top,
                            f.popularity.ge(6)&f.odds.ge(10)])


def fit_price(past):
    if past.empty or not past.final.gt(0).all():
        raise ValueError("missing closing price")
    x = price_x(past)
    c,s = x.mean(0),np.maximum(x.std(0),1e-7)
    z = (x-c)/s
    y = np.log(past.final/past.odds)
    w = np.linalg.solve(z.T@z+10*np.eye(z.shape[1]),z.T@(y-y.mean()))
    return dict(center=c.tolist(),scale=s.tolist(),weight=w.tolist(),
                through=str(past.day.max().date()),races=past.id.nunique())


def closing(frame,model):
    if pd.Timestamp(model["through"])>=frame.day.min():
        raise ValueError("future price data")
    z = (price_x(frame)-model["center"])/model["scale"]
    shift = pd.Series(z@model["weight"],index=frame.index)
    shifted = frame.odds*np.exp(shift-shift.groupby(frame.id).transform("mean"))
    total = (1/frame.odds).groupby(frame.id).transform("sum")
    estimate = shifted*(1/shifted).groupby(frame.id).transform("sum")/total
    # Preserve the inverse sum even when the physical minimum of 1 binds.
    for rid in frame.id[estimate.lt(1)].unique():
        idx = frame.id.eq(rid)
        inv = 1/estimate[idx]
        for _ in range(len(inv)):
            over = inv.gt(1)
            if not over.any():
                break
            free = inv.lt(1)
            inv[over] = 1
            inv[free] *= (total[idx].iloc[0]-(~free).sum())/inv[free].sum()
        estimate.loc[idx] = 1/inv
    return estimate


def compile_win(panel,h):
    f = entrants(panel)
    old = f[f.year.lt(2026)]
    forecast = predict(old)
    forecast = forecast[forecast.disagree].copy()
    forecast["bin"] = classify(forecast.ai5)
    correction = {}
    for key,g in forecast.groupby("bin"):
        correction[key] = ((target(g)[:,:2].sum(0)+10)/
                           (g[["ai1","ai2"]].sum().to_numpy()+10)).tolist()
    cal,rank = {},{}
    calibrate(old,f[f.year.eq(2026)].head(1),True,export=cal)
    horses,r = race_features(h[h["日付"].dt.year.le(2025)].copy(),start=2015)
    r["full"] = r.raw
    rank_dogs(horses,r,2025,export=rank)
    return dict(history=HISTORY_SHA,rank=rank,calibration=cal,correction=correction)


def ordered(field,m):
    odds = field.odds
    p = (1/odds)/(1/odds).sum()
    d = field[(field.popularity>=6)&(odds>=10)].copy()
    if len(field)<8 or len(d)<3:
        return d.iloc[:0]
    d["market"] = p.loc[d.index]
    d["price"] = np.log(d.market)
    rank = m["rank"]
    x = d[rank["columns"]].to_numpy(float)
    z = (np.where(np.isfinite(x),x,rank["center"])-rank["center"])/rank["scale"]
    d["prior"] = softmax(z@rank["weight"])*d.market.sum()
    return d.sort_values(["prior","odds","number"],ascending=[False,True,True])


def plans(field,model):
    d = ordered(field,model)
    if d.empty:
        return []
    def record(tag,picks,prob,stake):
        amount = np.asarray(stake)*100
        return dict(rule=tag,numbers=picks.number.astype(int).tolist(),yen=amount.tolist(),
                    probability=list(map(float,prob)),offered=picks.odds.tolist(),
                    projected=picks.estimate.tolist(),quoteEV=float((amount*prob)@picks.odds/600),
                    closingEV=float((amount*prob)@picks.estimate/600))
    top = d.iloc[0]
    result = [record("single",d.head(1),[top.prior],[6])]
    band = d[d.odds.lt(15)]
    fav = d.sort_values(["odds","number"]).iloc[0]
    if len(band)<2 or top.odds>=15 or top.number==fav.number:
        return result
    vals = dict(mass=d.market.sum(),sizeBand=len(band),disagree=True)
    for side,horse in zip(["first","second"],[top,band.iloc[1]]):
        vals[side+"market"],vals[side+"prior"] = horse.market,horse.prior
    t = pd.DataFrame([vals])
    spec = model["calibration"]
    z = (design(t,True)[0]-spec["center"])/spec["scale"]
    s = np.log(market(t)[0])
    s[:2] += np.column_stack([np.ones(2),z])@spec["weight"]
    p = softmax(s)
    ev = (p[:2]*[5,1])@band.odds.iloc[:2]/6
    p[:2] *= model["correction"][str(classify(ev))]
    p /= p.sum()
    result.append(record("pair",band.head(2),p[:2],[5,1]))
    return result


def features(history,entries):
    h = prior_features(history,entries)
    f = h.tail(len(entries)).copy()
    return f.rename(columns={"日付":"day","レースID":"id","馬番":"number","単勝オッズ":"odds","人気":"popularity"})


def verify_prices(f):
    if not (np.isfinite(f[["odds","popularity"]]).all().all() and f.odds.ge(1).all()
            and f.popularity.min()==1 and not f.number.duplicated().any()):
        raise ValueError("invalid field")


def compile_report(panel,h,args):
    model = compile_win(panel,h)
    recent = h[h["日付"].gt("2026-11-28")].rename(columns={
        "日付":"day","レースID":"id","馬番":"number","単勝オッズ":"odds","人気":"popularity"}).copy()
    evidence = {}
    for day in sorted(recent.day.unique()):
        key = pd.Timestamp(day).strftime("%Y%m%d")
        source = args.results/(key+".json")
        if not source.exists():
            source = args.results/"reports"/key/"ResultData.json"
        for race in read(source):
            if race["raceID"] in evidence or race["raceDate"].replace("-","")!=key:
                raise ValueError("bad outcome identity")
            evidence[race["raceID"]] = race
    payouts = {r["raceID"]:r for r in read(args.output/"win_payments.json")}
    blocks,ledger = [],[]
    for rid,g in recent.groupby("id"):
        verify_prices(g)
        result = pd.DataFrame(evidence[rid]["horses"]).set_index("number",verify_integrity=True)
        if set(g.number)!=set(result.index) or any(not k.startswith(result.at[n,"name"]+"_")
            for n,k in zip(g.number,g["馬キー"])):
            raise ValueError("roster mismatch "+rid)
        g = g.copy()
        g["final"] = g.number.map(result.finalOdds).astype(float)
        if not g.final.gt(0).all():
            g["final"] = np.nan
        blocks.append(g)
    data = pd.concat(blocks)
    quality = []
    for day,g in data.groupby("day"):
        past = data[data.day.lt(day)&data.final.notna()]
        if past.empty:
            continue
        g=g.copy()
        price = fit_price(past)
        g["estimate"] = closing(g.drop(columns="final"),price)
        for rid,u in g.groupby("id"):
            decisions = plans(u.drop(columns="final"),model)
            win, = [horse["number"] for horse in evidence[rid]["horses"] if horse["finishPosition"]==1]
            for entry in decisions:
                pay = 0
                if win in entry["numbers"]:
                    receipt = payouts[rid]
                    if receipt["winner"]!=win:
                        raise ValueError("receipt mismatch")
                    pay = receipt["yen"]*entry["yen"][entry["numbers"].index(win)]//100
                ledger.append(dict(day=day,id=rid,paid=pay,**entry))
            if u.final.notna().all():
                for label,t in [("all",u),("band",u[u.popularity.ge(6)&u.odds.ge(10)&u.odds.lt(15)])]:
                    if t.empty:
                        continue
                    err = lambda col:np.abs(np.log(t[col]/t.final)).mean()
                    quality.append(dict(day=day,id=rid,group=label,n=len(t),train=price["races"],
                                        unchanged=err("odds"),predicted=err("estimate")))
    if data.id.nunique()!=79 or data[data.final.notna()].id.nunique()!=56:
        raise ValueError("unexpected coverage")
    model["price"] = fit_price(data[data.final.notna()])
    (args.report/"win_model.json").write_text(json.dumps(model,indent=2,allow_nan=False)+"\n")
    save(quality,args.report,"price_errors")
    save(ledger,args.report,"win_ledger")
    report = []
    for tag,b in pd.DataFrame(ledger).groupby("rule"):
        for key in ["all","quoteEV","closingEV"]:
            t = b if key=="all" else b[b[key].ge(1)]
            report.append(dict(rule=tag,filter=key,n=len(t),hits=t.paid.gt(0).sum(),
                       hitPct=t.paid.gt(0).mean()*100,roi=t.paid.mean()/6,net=t.paid.sum()-600*len(t)))
    save(report,args.report,"win")


def train(args):
    from research_wide_residual import run_wide
    args.report.mkdir(parents=True,exist_ok=True)
    _,_,entries = frozen_inputs(args)
    panel = build_panel(args,first_year=2016,band_limit=15)
    h = prior_features(pd.read_parquet(args.history),entries)
    compile_report(panel,h,args)
    run_wide(args,entries)


def live_inputs(race):
    if (not verified_fresh_win_odds(race)[0] or race["captureQuality"]!="formal_10min"
            or race["predictionTiming"]!="live_10min" or not race["course"].startswith(("芝","ダ"))
            or "障" in race["raceName"]):
        raise ValueError("invalid source for flat race")
    h = pd.DataFrame(race["horses"])
    verify_prices(h)
    day = race["raceDate"]
    return pd.DataFrame({"日付":pd.Timestamp(day),"レースID":race["raceID"],"馬番":h.number,
              "馬キー":h.horseKey,"芝ダ":race["course"][0],"距離":int(race["course"][1:-1]),
              "人気":h.popularity,"単勝オッズ":h.odds,"頭数":len(h),"障害":False,
              "着順":np.nan,"初角":np.nan})


def check_time(race,now,model):
    day = race["raceDate"]
    if not model["price"]["through"] < day <= "2026-12-31":
        raise ValueError("outside model window")
    opened = window(day,race["startTime"],race["capturedAtJST"])
    updated = stamp(race["winOddsFreshness"]["sourceUpdatedAtJST"])
    deadline = min(stamp(day+"T"+race["startTime"]),updated+pd.Timedelta(minutes=30))
    if not opened<=now<deadline:
        raise ValueError("outside prediction window")
    return deadline


def record(args):
    model = read(MODEL)
    raw = load(args.root,args.day,args.race)
    race = raw["prediction"]
    h = live_inputs(race)
    deadline = check_time(race,datetime.now(JST),model)
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=model["history"] or model["history"]!=HISTORY_SHA:
        raise ValueError("history mismatch")
    f = features(pd.read_parquet(args.history),h)
    f["estimate"] = closing(f,model["price"])
    candidates = plans(f,model)
    now = datetime.now(JST)
    check_time(race,now,model)
    if stamp(raw["recordedAtJST"])>now:
        raise ValueError("future input")
    data = dict(researchOnly=True,version=1,source=raw["fingerprint"],day=args.day,id=args.race,
                created=now.isoformat(),deadline=deadline.isoformat(),model=digest(model),
                candidates=candidates,roster={str(x["number"]):x["name"] for x in race["horses"]},
                decisions={p["rule"]:{k:p[k]>=1 for k in ["quoteEV","closingEV"]} for p in candidates})
    data["fingerprint"] = digest(data)
    path = args.folder/args.day/(args.race+".json")
    if not write_first(path,data,deadline,lambda:datetime.now(JST)):
        raise ValueError("missed deadline")
    return path


def check_record(data):
    unsigned = {k:v for k,v in data.items() if k!="fingerprint"}
    if (data["fingerprint"]!=digest(unsigned) or data["researchOnly"] is not True
            or stamp(data["created"])>=stamp(data["deadline"])):
        raise ValueError("invalid prediction record")


def reconcile(data,result,amount):
    check_record(data)
    if (result["raceID"]!=data["id"] or result["raceDate"]!=data["day"]
            or {str(h["number"]):h["name"] for h in result["horses"]}!=data["roster"]
            or len(result["horses"])!=len(data["roster"])
            or stamp(result["resultUpdatedAtJST"])<=stamp(data["created"])):
        raise ValueError("result mismatch")
    winner, = [h["number"] for h in result["horses"] if h.get("finishPosition")==1]
    if (amount["raceID"]!=data["id"] or amount["winner"]!=winner or
        type(amount["yen"])!=int or amount["yen"]<=0 or amount["yen"]%10):
        raise ValueError("official win dividend required")
    rows = []
    for item in data["candidates"]:
        paid = sum(v//100*amount["yen"] for n,v in zip(item["numbers"],item["yen"],strict=True) if n==winner)
        for k,entered in data["decisions"][item["rule"]].items():
            rows.append(dict(rule=item["rule"],price=k,stake=600 if entered else 0,
                             returned=paid if entered else 0))
    return dict(researchOnly=True,id=data["id"],prediction=data["fingerprint"],rows=rows)


def settle(args):
    data = read(args.record)
    check_record(data)
    raw = load(args.root,data["day"],data["id"])
    race = raw["prediction"]
    model = read(MODEL)
    if (raw["fingerprint"]!=data["source"] or digest(model)!=data["model"]
        or check_time(race,stamp(data["created"]),model)!=stamp(data["deadline"])):
        raise ValueError("source mismatch")
    live_inputs(race)
    result, = [r for r in read(args.results) if r["raceID"]==data["id"]]
    amount, = [p for p in read(args.payments) if p["raceID"]==data["id"]]
    out = reconcile(data,result,amount)
    with args.record.with_suffix(".settled.json").open("x") as stream:
        json.dump(out,stream,indent=2)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="mode",required=True)
    fit=sub.add_parser("train")
    for key in ("book","receipts","output","history","report","cache","artifact","snapshots","results"):
        fit.add_argument("--"+key,type=Path,required=True)
    fit.add_argument("--pilot",type=Path,nargs="+",required=True)
    live=sub.add_parser("record")
    live.add_argument("--day",required=True)
    live.add_argument("--race",required=True)
    for key in ("root","history","folder"):
        live.add_argument("--"+key,type=Path,required=True)
    finish=sub.add_parser("settle")
    for key in ("root","record","results","payments"):
        finish.add_argument("--"+key,type=Path,required=True)
    args=parser.parse_args()
    {"train":train,"record":record,"settle":settle}[args.mode](args)
