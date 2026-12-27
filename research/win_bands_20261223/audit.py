"""Win bands for display. The race outcome never enters classification."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "production"))
from replay_decision_v2 import cases, read


def classify(ai, market):
    if not (0 < ai <= 100 and 0 < market <= 100):
        return "unknown"
    if min(ai, market) >= 20:
        return "high"
    if max(ai, market) <= 2:
        return "low"
    return "middle"


def saved():
    meta = {}
    rows = []
    for r in read(ROOT/"AlignedPortfolioReview.json")["races"]:
        if r["resultState"] != "matched" or not "2026-11-07" <= r["raceDate"] <= "2026-12-20":
            continue
        rid = r["raceID"]
        day = r["raceDate"].replace("-", "")
        raw = read(ROOT/"reports"/day/"portfolio_live10"/(rid+".json"))
        p = raw["prediction"]
        assert raw["fingerprint"] == r["inputFingerprint"] and p["raceID"] == rid
        assert rid not in meta and p["raceDate"] == r["raceDate"]
        post = datetime.fromisoformat(r["raceDate"]+"T"+r["startTime"]+"+09:00")
        assert datetime.fromisoformat(raw["recordedAtJST"]) < post
        meta[rid] = r
        for h in p["horses"]:
            rows.append((rid, h["number"], h["name"], h["aiProbability"], h["marketProbability"],
                         h.get("aiTop3Probability"), r["actualFinish"].get(str(h["number"]))))
    return meta, pd.DataFrame(rows, columns="rid number name ai market top3 position".split())


def synced(meta):
    rows = []
    for day,rid,p,w,f,top,paid in cases(Counter()):
        assert set(top) == {int(n) for n,k in meta[rid]["actualFinish"].items() if k in (1,2,3)}
        for h in p["horses"]:
            n = h["number"]
            rows.append((rid, n, h["name"], f["ai"]["top"][n][0]*100, f["market"]["top"][n][0]*100,
                         f["ai"]["top"][n][2]*100, meta[rid]["actualFinish"].get(str(n))))
    return pd.DataFrame(rows, columns="rid number name ai market top3 position".split())


def historical():
    from decision_history_study import dataset
    dates,valid,_,pos,X,_,_ = dataset()
    w = np.exp(-X[:,:,0])*valid
    market = 100*w/w.sum(axis=1,keepdims=True)
    for year in [2025,2026]:
        i,j = np.where(valid & ((dates.astype("datetime64[Y]").astype(int)+1970)==year)[:,None])
        yield str(year),pd.DataFrame(dict(rid=i,number=j,position=pos[i,j],market=market[i,j]))


def evaluate(x, sample, method):
    assert not x.duplicated(["rid","number"]).any()
    race_count = x.rid.nunique()
    for k in {"market", "ai"} & set(x):
        assert x[k].between(0,100,inclusive="right").all()
        assert x.groupby("rid")[k].sum().sub(100).abs().max() < .05
    a = x.market if method == "market" else x.ai
    m = x.ai if method == "ai" else x.market
    b = [classify(i,j) for i,j in zip(a,m)]
    x = x.assign(band=b, win=x.position.eq(1), placed=x.position.isin([1,2,3]))
    assert x.groupby("rid").win.sum().eq(1).all() and x.groupby("rid").placed.sum().eq(3).all()
    assert "unknown" not in b
    for band in ("high","middle","low"):
        g = x[x.band==band]
        wins = int(g.win.sum())
        affected = g.rid.nunique()
        yield dict(sample=sample,method=method,band=band,races=race_count,with_band=affected,
                   horses=len(g),wins=wins,second_third=int(g.placed.sum())-wins,
                   win_pct=round(100*wins/len(g),3) if len(g) else None,
                   top3_pct=round(100*g.placed.mean(),3) if len(g) else None,
                   races_won_pct=round(100*wins/race_count,3),
                   won_if_present_pct=round(100*wins/affected,3) if affected else None)


if __name__=="__main__":
    assert [classify(*p) for p in [(20,20),(2,2),(2,2.001),(19.999,20),(28,1),(0,1),(float("nan"),2)]] == [
        "high","low","middle","middle","middle","unknown","unknown"]
    meta,x = saved()
    s = synced(meta)
    rows = []
    for label,data in [("saved",x),("sync",s)]:
        for method in ["both","market","ai"]:
            rows.extend(evaluate(data,label,method))
    for label,data in historical():
        rows.extend(evaluate(data,label,"market"))
    report=pd.DataFrame(rows)
    report.to_csv(HERE/"summary.csv",index=False)
    print(report.to_string(index=False))
