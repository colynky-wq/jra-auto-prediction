"""Research-only actual-going-conditioned history on verified lap-covered races.

Historical going is observed post-race metadata, a proxy for the information
available before post. This does not verify live T-10 availability.
Compare identical matched cohorts; no alteration to frozen predictions.
"""
from __future__ import annotations

import hashlib
import json
import sys

import numpy as np
import pandas as pd

import research_longshot_top3_v2 as v2
import research_longshot_group_ablation as ab
from longshot_v5_lap_features import load

GOINGS = ("良","稍重","重","不良")
CONDITION = ("goingSlightlyHeavy","goingHeavy","goingBad")
HISTORY = ("exactGoingStarts","exactGoingPlace","exactGoingFinish",
           "wetDryStarts","wetDryPlace","wetDryFinish",
           "sameSurfaceStarts","sameSurfacePlace","sameSurfaceFinish")
OUT = v2.ROOT / "research/model_candidates/longshot_going_conditioned_20261212"


def build(h, records):
    h = h[["レースID","馬番","馬キー","日付","芝ダ","距離","頭数","着順","障害"]].copy()
    h["日付"] = pd.to_datetime(h["日付"]).dt.normalize()
    if h.duplicated(["レースID","馬番"]).any():
        raise ValueError("duplicate entrants")
    h = h.sort_values(["日付","レースID","馬番"]).reset_index(drop=True)
    meta = h.drop_duplicates("レースID").set_index("レースID")
    going = {}
    for rid, r in records.items():
        if r is None or rid not in meta.index:
            continue
        m = meta.loc[rid]
        if (pd.Timestamp(r["raceDate"]) != m["日付"] or r["surface"] != m["芝ダ"]
                or r["distanceM"] != m["距離"] or r["going"] not in GOINGS):
            raise ValueError("verified lap/history identity mismatch: "+rid)
        going[rid] = r["going"]
    h["going"] = h["レースID"].map(going)
    h = h.loc[h.going.notna() & ~h["障害"].fillna(True).astype(bool)].copy()
    # Exclude ambiguous horse-days from BOTH historical updates and features.
    h = h.loc[h["馬キー"].notna() & ~h.duplicated(["馬キー","日付"],keep=False)].copy()
    h["wet"] = h.going.ne("良")
    h["goingSlightlyHeavy"] = h.going.eq("稍重").astype(float)
    h["goingHeavy"] = h.going.eq("重").astype(float)
    h["goingBad"] = h.going.eq("不良").astype(float)
    rank = pd.to_numeric(h["着順"],errors="coerce")
    field = pd.to_numeric(h["頭数"],errors="coerce")
    valid = rank.ge(1) & rank.le(field) & field.ge(3)
    h["n"] = valid.astype(float)
    h["hit"] = (valid & rank.le(3)).astype(float)
    h["rel"] = (rank/field).where(valid,0.)
    for keys, prefix in [
        (["馬キー","芝ダ","going"],"exactGoing"),
        (["馬キー","芝ダ","wet"],"wetDry"),
        (["馬キー","芝ダ"],"sameSurface")]:
        # Rows are chronological and a horse appears at most once per date.
        p = h.groupby(keys,sort=False)[["n","hit","rel"]].cumsum() - h[["n","hit","rel"]]
        h[prefix+"Starts"] = np.log1p(p.n)
        h[prefix+"Place"] = (p.hit + .42) / (p.n+2)
        h[prefix+"Finish"] = (p.rel+1.) / (p.n+2)
    return h[["レースID","馬番",*CONDITION,*HISTORY]]


def smoke():
    rows=[]; records={}
    for i,day in enumerate(pd.date_range("2024-01-01",periods=6)):
        rid=f"2024050101{i+1:02d}"
        g="良" if i%2==0 else "重"
        records[rid]={"raceDate":day.date().isoformat(),"surface":"芝","distanceM":1600,"going":g}
        rows.append({"レースID":rid,"馬番":1,"馬キー":"test","日付":day,
                     "芝ダ":"芝","距離":1600,"頭数":8,"着順":2,"障害":False})
    h=pd.DataFrame(rows)
    a=build(h,records)
    assert a.iloc[0].exactGoingStarts==0
    assert np.isclose(a.iloc[2].exactGoingStarts,np.log(2))
    assert np.isclose(a.iloc[2].sameSurfaceStarts,np.log(3))
    h.loc[h.index[-1],"着順"]=8
    pd.testing.assert_frame_equal(a,build(h,records))
    # Changing a prior outcome changes the relevant future profile only.
    h.loc[h.index[0],"着順"]=8
    b=build(h,records)
    assert a.iloc[0].exactGoingPlace==b.iloc[0].exactGoingPlace
    assert a.iloc[2].exactGoingPlace>b.iloc[2].exactGoingPlace
    assert a.iloc[1].exactGoingPlace==b.iloc[1].exactGoingPlace
    print("GOING_CONDITION_SMOKE_OK",flush=True)


def main():
    smoke()
    if "--smoke" in sys.argv:
        return
    h=pd.read_parquet(v2.HISTORY)
    if list(h.columns)!=v2.BASE_COLS:
        raise ValueError("history schema mismatch")
    records,archive=load(v2.ROOT/"research/laps")
    features=build(h,records)
    priors=v2.place_history(h)
    safe=h.copy()
    safe["馬体重"]=pd.to_numeric(safe["馬体重"],errors="coerce").fillna(480.)
    def attach(full):
        d=v2.add_extras(v2.prepare_longshot(full),priors)
        # Retain all eligible horses in each included race; never silently
        # evaluate a partial set after joining the going observations.
        d=d.merge(features,on=["レースID","馬番"],how="left",validate="one_to_one")
        ok=d[list(CONDITION+HISTORY)].notna().all(axis=1)
        complete=ok.groupby(d["レースID"],sort=False).transform("all")
        return d.loc[complete].reset_index(drop=True)
    older=attach(v2.prepare_history(safe))
    recent=attach(v2.prepare_2026(safe))
    years=pd.to_datetime(older["日付"]).dt.year
    train24=older.loc[years.le(2024)].copy()
    test25=older.loc[years.eq(2025)].copy()
    train25=older.loc[years.le(2025)].copy()
    variants={"full":ab.FULL,"current_going":ab.FULL+CONDITION,
              "surface_history":ab.FULL+CONDITION+HISTORY[-3:],
              "going_conditioned":ab.FULL+CONDITION+HISTORY}
    report={"researchOnly":True,"candidatePromotionApproved":False,
            "formalPredictionAIChanged":False,"autoBetEnabled":False,
            "sourceHistorySha256":hashlib.sha256(v2.HISTORY.read_bytes()).hexdigest(),
            "lapArchive":archive,"variants":variants,"rounds":ab.ROUNDS,"periods":{},
            "limitations":["Historical closing odds and final going, not frozen T10.",
                 "Only races with verified going coverage; not representative of every race.",
                 "Restricted training cohorts differ from previous full-history experiments.",
                 "Past outcomes only; current going itself is a historical proxy.",
                 "No profit evidence or automatic promotion."]}
    OUT.mkdir(parents=True,exist_ok=True)
    for year,fit,test in [("2025",train24,test25),("2026",train25,recent)]:
        assert len(fit)>=1500 and len(test)>=1500
        assert fit["日付"].max()<test["日付"].min()
        full=ab.predict(test,ab.train(fit,ab.FULL),ab.FULL)
        _,market=v2.training_targets(test)
        scores={"market":ab.metrics(test,market,full),"full":ab.metrics(test,full,full)}
        for name,cols in variants.items():
            if name=="full":
                continue
            p=ab.predict(test,ab.train(fit,cols),cols)
            scores[name]=ab.metrics(test,p,full)
            print("GOING_CONDITION_RESULT",year,name,json.dumps(scores[name],ensure_ascii=False),flush=True)
        coverage={"fitRaces":int(fit["レースID"].nunique()),"fitHorses":len(fit),
                  "testRaces":int(test["レースID"].nunique()),"testHorses":len(test),
                  "priorExactGoingHorses":int(test.exactGoingStarts.gt(0).sum()),
                  "priorWetDryHorses":int(test.wetDryStarts.gt(0).sum())}
        print("GOING_CONDITION_COVERAGE",year,json.dumps(coverage),flush=True)
        report["periods"][year]={"metrics":scores,"coverage":coverage}
        (OUT/"research.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print("GOING_CONDITION_COMPLETE",report["sourceHistorySha256"],flush=True)


if __name__=="__main__":
    main()
