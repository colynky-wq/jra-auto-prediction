"""Isolate within-race ranking value from between-race longshot mass calibration.

Fixed 2x2 counterfactual experiment, not a new betting strategy.
All transformations use only model/market probabilities from the same race.
"""
from __future__ import annotations
import hashlib
import json
import sys
import numpy as np
import pandas as pd
import research_longshot_top3_v2 as v2
import research_longshot_group_ablation as ab

OUT=v2.ROOT/"research/model_candidates/longshot_residual_decomposition_20261212"

def mass_match(p, target, codes):
    """Find one common logit offset per race matching target expected count."""
    p=np.asarray(p,float)
    target=np.asarray(target,float)
    codes=np.asarray(codes,int)
    n=int(codes.max())+1
    if not (len(p)==len(target)==len(codes) and np.isfinite(p).all()
            and np.isfinite(target).all() and ((p>0)&(p<1)).all()
            and ((target>0)&(target<1)).all()):
        raise ValueError("invalid matched probabilities")
    desired=np.bincount(codes,weights=target,minlength=n)
    z=v2.logit(p)
    lo=np.full(n,-35.)
    hi=np.full(n,35.)
    for _ in range(55):
        mid=(lo+hi)/2
        mass=np.bincount(codes,weights=v2.sigmoid(z+mid[codes]),minlength=n)
        below=mass<desired
        lo=np.where(below,mid,lo)
        hi=np.where(below,hi,mid)
    out=v2.sigmoid(z+((lo+hi)/2)[codes])
    assert np.max(np.abs(np.bincount(codes,weights=out,minlength=n)-desired))<1e-8
    return out

def variants(market,full,codes):
    return {"market":market,
            "market_rank_ai_mass":mass_match(market,full,codes),
            "ai_rank_market_mass":mass_match(full,market,codes),
            "full":full}

def ranking_auc(data,p):
    """Equal-race pairwise concordance for hit vs nonhit longshots."""
    d=pd.DataFrame({"race":data["レースID"].astype(str).to_numpy(),
                    "p":p,"y":data["着順"].le(3).astype(int).to_numpy()})
    d["rank"]=d.groupby("race").p.rank(method="average")
    d["positiveRank"]=d["rank"]*d["y"]
    g=d.groupby("race").agg(n=("y","size"),hits=("y","sum"),rankSum=("positiveRank","sum"))
    g=g.loc[g.hits.gt(0)&g.hits.lt(g.n)]
    auc=(g.rankSum-g.hits*(g.hits+1)/2)/(g.hits*(g.n-g.hits))
    return {"auc":float(auc.mean()),"informativeRaces":len(g)}

def score(data,p,full,market,codes):
    r=ab.metrics(data,p,full)
    y=data["着順"].le(3).astype(int).to_numpy()
    pred=np.bincount(codes,weights=p)
    actual=np.bincount(codes,weights=y)
    r.update({"ranking":ranking_auc(data,p),
              "expectedLongshotPodiumCount":float(pred.mean()),
              "observedLongshotPodiumCount":float(actual.mean()),
              "countMSE":float(np.mean((pred-actual)**2)),
              "pairedBrierVsMarket":v2.paired(data,p,market)})
    return r

def smoke():
    m=np.array([.12,.22,.31,.07,.08,.3])
    f=np.array([.18,.27,.22,.06,.17,.28])
    c=np.array([0,0,0,1,1,1])
    a=variants(m,f,c)
    for i in (0,1):
        mask=c==i
        assert np.array_equal(np.argsort(a["market_rank_ai_mass"][mask]),np.argsort(m[mask]))
        assert np.array_equal(np.argsort(a["ai_rank_market_mass"][mask]),np.argsort(f[mask]))
        assert np.isclose(a["market_rank_ai_mass"][mask].sum(),f[mask].sum())
        assert np.isclose(a["ai_rank_market_mass"][mask].sum(),m[mask].sum())
    print("RESIDUAL_DECOMPOSITION_SMOKE_OK",flush=True)

def main():
    smoke()
    if "--smoke" in sys.argv:
        return
    h=pd.read_parquet(v2.HISTORY)
    assert list(h.columns)==v2.BASE_COLS
    prior=v2.place_history(h)
    safe=h.copy()
    safe["馬体重"]=pd.to_numeric(safe["馬体重"],errors="coerce").fillna(480.)
    older=v2.add_extras(v2.prepare_longshot(v2.prepare_history(safe)),prior)
    fit23,val24,test25=v2.split_longshot(older)
    fit25=pd.concat([fit23,val24,test25],ignore_index=True)
    test26=v2.add_extras(v2.prepare_longshot(v2.prepare_2026(safe)),prior)
    report={"researchOnly":True,"formalPredictionAIChanged":False,
        "candidatePromotionApproved":False,"autoBetEnabled":False,
        "sourceHistorySha256":hashlib.sha256(v2.HISTORY.read_bytes()).hexdigest(),
        "rounds":ab.ROUNDS,"sourceRows":len(h),"periods":{},
        "limitations":["Historical closing odds; previously examined years.",
            "Within-race rank and expected count separated mechanically, not causally.",
            "Only eligible longshots; total podium probability over all horses not constrained.",
            "Not a return study or prospective validation; no promotion."]}
    OUT.mkdir(parents=True,exist_ok=True)
    for year,fit,test in [("2025",fit23,test25),("2026",fit25,test26)]:
        assert fit["日付"].max()<test["日付"].min()
        test=test.reset_index(drop=True)
        codes=pd.factorize(test["レースID"].astype(str),sort=False)[0]
        full=ab.predict(test,ab.train(fit,ab.FULL),ab.FULL)
        _,market=v2.training_targets(test)
        p=variants(market,full,codes)
        scores={k:score(test,v,full,market,codes) for k,v in p.items()}
        # A common offset cannot change within-race order except numerical ties.
        for k in ("market_rank_ai_mass","ai_rank_market_mass"):
            reference="market" if k=="market_rank_ai_mass" else "full"
            left=v2.top_picks(test,p[k])["馬番"].to_numpy()
            right=v2.top_picks(test,p[reference])["馬番"].to_numpy()
            scores[k]["topPickChangesVsRankSource"]=int((left!=right).sum())
        report["periods"][year]=scores
        print("RESIDUAL_DECOMPOSITION_RESULT",year,json.dumps(scores,ensure_ascii=False),flush=True)
        (OUT/"research.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print("RESIDUAL_DECOMPOSITION_COMPLETE",report["sourceHistorySha256"],flush=True)

if __name__=="__main__":
    main()
