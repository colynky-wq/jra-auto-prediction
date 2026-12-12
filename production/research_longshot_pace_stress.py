"""Past race pace-position stress proxies, NOT observed interference.
Research-only, fixed chronological comparisons against the same controls.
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

COMPONENTS=("pacePastCount","paceLastDeviation","paceRecentDeviation",
            "paceLastPosition","paceRecentPosition","paceRecentClosing",
            "paceRecentGain")
INTERACTIONS=("paceLastStress","paceMeanStress","paceHighStressCount",
              "paceHighStressFinish","paceLastStressClosing",
              "paceMeanStressClosing")
OUT=v2.ROOT/"research/model_candidates/longshot_pace_stress_20261212"

def prior_reference(frame, keys, minimum=20):
    daily=frame.groupby(keys+["day"],observed=True,sort=True).early.agg(["sum","count"]).reset_index()
    groups=daily.groupby(keys,observed=True,sort=False)
    count=groups["count"].cumsum()-daily["count"]
    total=groups["sum"].cumsum()-daily["sum"]
    daily["ref"]=total/count.where(count>=minimum)
    return frame[keys+["day"]].merge(daily[keys+["day","ref"]],
        on=keys+["day"],how="left",validate="many_to_one").ref.to_numpy()

def build(history, records):
    h=history[["レースID","馬番","馬キー","日付","芝ダ","距離","頭数","着順","障害","初角","上がり3F","タイム秒"]].copy()
    h["日付"]=pd.to_datetime(h["日付"]).dt.normalize()
    h=h.sort_values(["日付","レースID","馬番"]).reset_index(drop=True)
    if h.duplicated(["レースID","馬番"]).any():
        raise ValueError("duplicate race/horse")
    meta=h.drop_duplicates("レースID").set_index("レースID")
    rows=[]
    for rid,r in records.items():
        if r is None or rid not in meta.index:
            continue
        m=meta.loc[rid]
        if (pd.Timestamp(r["raceDate"])!=m["日付"] or r["surface"]!=m["芝ダ"]
                or r["distanceM"]!=m["距離"]):
            raise ValueError("lap/history metadata mismatch "+rid)
        if r["distanceM"]<1000 or (rid[4:6]=="04" and r["surface"]=="芝" and r["distanceM"]==1000):
            continue
        rows.append(dict(race=rid,day=pd.Timestamp(r["raceDate"]),venue=rid[4:6],
            surface=r["surface"],distance=r["distanceM"],course=r["courseDetail"],
            going=r["going"],endpoint=r["earlyRecordedDistanceM"],
            early=float(r["earlyRecordedTimeSeconds"]),late=float(r["raceLast600mSeconds"]),
            winner=float(r["winnerTimeSeconds"])))
    laps=pd.DataFrame(rows)
    if laps.empty:
        raise ValueError("no usable lap races")
    exact=["venue","surface","distance","course","going","endpoint"]
    coarse=["venue","surface","distance","course","endpoint"]
    a=prior_reference(laps,exact,20)
    b=prior_reference(laps,coarse,35)
    ref=np.where(np.isfinite(a),a,b)
    # Positive deviation means unusually FAST early pace in seconds / 200m.
    laps["fast"]=(ref-laps.early)*200/laps.endpoint
    lookup=laps.set_index("race")
    rank=pd.to_numeric(h["着順"],errors="coerce")
    corner=pd.to_numeric(h["初角"],errors="coerce")
    field=pd.to_numeric(h["頭数"],errors="coerce")
    closing=pd.to_numeric(h["上がり3F"],errors="coerce")
    time=pd.to_numeric(h["タイム秒"],errors="coerce")
    rid=h["レースID"]
    winner=time.where(rank.eq(1)).groupby(rid).transform("max")
    ok=~h["障害"].fillna(True).astype(bool)&field.ge(3)&rank.between(1,field)&corner.between(1,field)
    ok &= (winner-rid.map(lookup.winner)).abs().le(.11)
    ok &= h.groupby(rid)["馬番"].transform("size").eq(field)
    ok &= rank.eq(1).groupby(rid).transform("sum").eq(1)
    valid=ok & rid.map(lookup.fast).notna()
    h["fast"]=rid.map(lookup.fast).clip(-3,3).where(valid)
    h["position"]=((corner-1)/(field-1)).where(valid)
    h["finish"]=((rank-1)/(field-1)).where(valid)
    h["gain"]=h.position-h.finish
    h["closing"]=(rid.map(lookup.late)-closing).where(valid&closing.between(25,60))
    # Fast pace near front or slow pace near rear => positive hypothesized load.
    h["stress"]=h.fast*(1-2*h.position)
    h["stressClosing"]=h.stress*h.closing
    unique=h.loc[h["馬キー"].notna()&~h.duplicated(["馬キー","日付"],keep=False)].copy()
    def previous(name):
        g=unique.groupby("馬キー",sort=False)[name]
        return pd.concat([g.shift(k) for k in range(1,6)],axis=1)
    fast=previous("fast"); pos=previous("position"); close=previous("closing")
    gain=previous("gain"); stress=previous("stress"); finish=previous("finish")
    cross=previous("stressClosing")
    high=stress.gt(.15)&stress.notna()
    unique["pacePastCount"]=fast.notna().sum(axis=1)
    unique["paceLastDeviation"]=fast.iloc[:,0]
    unique["paceRecentDeviation"]=fast.iloc[:,:3].mean(axis=1)
    unique["paceLastPosition"]=pos.iloc[:,0]
    unique["paceRecentPosition"]=pos.iloc[:,:3].mean(axis=1)
    unique["paceRecentClosing"]=close.iloc[:,:3].mean(axis=1)
    unique["paceRecentGain"]=gain.iloc[:,:3].mean(axis=1)
    unique["paceLastStress"]=stress.iloc[:,0]
    unique["paceMeanStress"]=stress.iloc[:,:3].mean(axis=1)
    unique["paceHighStressCount"]=high.sum(axis=1)
    unique["paceHighStressFinish"]=(finish.where(high).sum(axis=1)+1)/(high.sum(axis=1)+2)
    unique["paceLastStressClosing"]=cross.iloc[:,0]
    unique["paceMeanStressClosing"]=cross.iloc[:,:3].mean(axis=1)
    result=h[["レースID","馬番"]].merge(unique[["レースID","馬番",*COMPONENTS,*INTERACTIONS]],
          on=["レースID","馬番"],how="left",validate="one_to_one")
    for c in COMPONENTS+INTERACTIONS:
        result[c]=result[c].fillna(.5 if c in ("paceLastPosition","paceRecentPosition","paceHighStressFinish") else 0.)
    return result

def smoke():
    rows=[]; records={}
    for i,day in enumerate(pd.date_range("2024-01-01",periods=42)):
        rid=f"2024050101{i+1:02d}"
        records[rid]=dict(raceDate=day.date().isoformat(),surface="芝",distanceM=1600,
            courseDetail="test",going="良",earlyRecordedDistanceM=600,
            earlyRecordedTimeSeconds=35+(i%3)*.2,raceLast600mSeconds=34,winnerTimeSeconds=96)
        for n in (1,2,3):
            rows.append({"レースID":rid,"馬番":n,"馬キー":f"h{n}","日付":day,"芝ダ":"芝","距離":1600,
                "頭数":3,"着順":n,"障害":False,"初角":n,"上がり3F":34+n*.1,"タイム秒":96+(n-1)*.2})
    h=pd.DataFrame(rows)
    a=build(h,records)
    assert a.pacePastCount.max()==5
    assert a.paceLastStress.abs().max()>0
    h.loc[h["日付"].eq(h["日付"].max()),"初角"]=2
    h.loc[h["日付"].eq(h["日付"].max()),"上がり3F"]=40
    pd.testing.assert_frame_equal(a,build(h,records))
    print("PACE_STRESS_SMOKE_OK",flush=True)

def main():
    smoke()
    if "--smoke" in sys.argv:
        return
    h=pd.read_parquet(v2.HISTORY)
    assert list(h.columns)==v2.BASE_COLS
    records,archive=load(v2.ROOT/"research/laps")
    extra=build(h,records)
    priors=v2.place_history(h)
    safe=h.copy()
    safe["馬体重"]=pd.to_numeric(safe["馬体重"],errors="coerce").fillna(480.)
    def attach(d):
        d=v2.add_extras(v2.prepare_longshot(d),priors)
        return d.merge(extra,on=["レースID","馬番"],how="left",validate="one_to_one")
    older=attach(v2.prepare_history(safe))
    recent=attach(v2.prepare_2026(safe))
    years=pd.to_datetime(older["日付"]).dt.year
    fit24=older.loc[years.eq(2024)].copy()
    test25=older.loc[years.eq(2025)].copy()
    fit25=older.loc[years.between(2024,2025)].copy()
    variants={"full":ab.FULL,"coverage":ab.FULL+COMPONENTS[:1],
              "pace_components":ab.FULL+COMPONENTS,
              "pace_stress":ab.FULL+COMPONENTS+INTERACTIONS}
    report={"researchOnly":True,"candidatePromotionApproved":False,"formalPredictionAIChanged":False,
            "autoBetEnabled":False,"sourceHistorySha256":hashlib.sha256(v2.HISTORY.read_bytes()).hexdigest(),
            "lapArchive":archive,"rounds":ab.ROUNDS,"variants":variants,"periods":{},
            "limitations":["Past pace-position interaction is a hypothesis, not verified interference.",
            "Historical closing odds; already examined periods; no live or return evaluation.",
            "Training limited to lap era 2024 onward; same cohorts for all variants.",
            "Missing measurements retained with coverage and fixed imputation; no current results used."]}
    OUT.mkdir(parents=True,exist_ok=True)
    for year,fit,test in [("2025",fit24,test25),("2026",fit25,recent)]:
        assert fit["日付"].max()<test["日付"].min()
        base=ab.predict(test,ab.train(fit,ab.FULL),ab.FULL)
        _,market=v2.training_targets(test)
        scores={"market":ab.metrics(test,market,base),"full":ab.metrics(test,base,base)}
        for name,cols in variants.items():
            if name=="full":
                continue
            p=ab.predict(test,ab.train(fit,cols),cols)
            scores[name]=ab.metrics(test,p,base)
            print("PACE_STRESS_RESULT",year,name,json.dumps(scores[name],ensure_ascii=False),flush=True)
        coverage={"fitRaces":int(fit["レースID"].nunique()),"testRaces":int(test["レースID"].nunique()),
            "coveredHorses":int(test.pacePastCount.gt(0).sum()),"testHorses":len(test),
            "highStressHorses":int(test.paceHighStressCount.gt(0).sum())}
        print("PACE_STRESS_COVERAGE",year,json.dumps(coverage),flush=True)
        report["periods"][year]={"metrics":scores,"coverage":coverage}
        (OUT/"research.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print("PACE_STRESS_COMPLETE",report["sourceHistorySha256"],flush=True)

if __name__=="__main__":
    main()
