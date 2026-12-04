"""Historical Top3 multi-model comparison. Research only; no live odds or wagering.
Frozen chronological split: fit <=2023, mixture fit 2024, report 2025.
2025 has been examined by the wider project; not pristine independent evidence.
Closing odds are historical proxies, NOT pre-post odds.
"""
import argparse,hashlib,json,sys
from pathlib import Path
from statistics import mean
import numpy as np
import pandas as pd
import lightgbm as lgb
import xgboost as xgb
import catboost
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from scipy.optimize import minimize
import joblib
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"production"))
from feature_engine import ALLF,add_rating,add_features
from train_top2_top3_models import BASE_COLS,plackett_luce_top2_top3
SEED=20261205
FEATURES=list(ALLF)+["market_top3_logit"]
NAMES=["market","logistic","lightgbm","xgboost","catboost"]
def require(ok,why):
    if not ok: raise ValueError(why)
def logit(p):
    p=np.clip(p,1e-9,1-1e-9)
    return np.log(p/(1-p))
def sigmoid(z):
    return 1/(1+np.exp(-np.clip(z,-50,50)))
def prepare(path):
    hist=pd.read_parquet(path)
    require(list(hist.columns)==BASE_COLS,"unexpected history columns")
    h=hist.copy();h["日付"]=pd.to_datetime(h["日付"],errors="coerce").dt.normalize()
    require(h["日付"].notna().all(),"invalid dates")
    h=h[h["日付"].dt.year<=2025].copy()
    unsafe=h.duplicated(["日付","馬キー"],keep=False)|h.duplicated(["レースID","馬番"],keep=False)|h["馬キー"].isna()
    bad_ids=set(h.loc[unsafe,"レースID"])
    h=h[~h["レースID"].isin(bad_ids)].sort_values(["日付","レースID","馬番"]).reset_index(drop=True)
    # Prevent future-dependent global bodyweight median in shared feature engine.
    # Preserve historical records with missing body input, but exclude those races from scoring/fitting.
    bad_body=set(h.loc[h["馬体重"].isna()|h["増減"].isna(),"レースID"])
    h["馬体重"]=h["馬体重"].fillna(470);h["増減"]=h["増減"].fillna(0)
    h=add_features(add_rating(h))
    d=h[h["対象"].fillna(False)&h["着順"].notna()&h["単勝オッズ"].ge(1)&~h["レースID"].isin(bad_body)].copy()
    g=d.groupby("レースID",sort=False)
    n=g["馬番"].transform("size")
    ok=d["頭数"].eq(n)&n.ge(4)&d["着順"].between(1,n)
    for k in (1,2,3):
        ok &= d["着順"].eq(k).groupby(d["レースID"]).transform("sum").eq(1)
    ok=ok.groupby(d["レースID"]).transform("all")
    d=d[ok].reset_index(drop=True)
    d["市場確率"]=(1/d["単勝オッズ"])/(1/d["単勝オッズ"]).groupby(d["レースID"]).transform("sum")
    d["市場ロジット"]=logit(d["市場確率"].to_numpy())
    _,p3=plackett_luce_top2_top3(d)
    d["market_top3"]=p3;d["market_top3_logit"]=logit(p3)
    require(np.isfinite(d[FEATURES].to_numpy(dtype=float)).all(),"nonfinite features")
    require(np.isfinite(p3).all(),"nonfinite market")
    return d,{"sourceRows":len(hist),"historyRowsThrough2025":len(h),"excludedUnsafeRaces":len(bad_ids),"excludedMissingBodyRaces":len(bad_body),"eligibleRows":len(d),"eligibleRaces":d["レースID"].nunique()}
def split(d):
    return [d[d["日付"].dt.year<=2023].reset_index(drop=True),d[d["日付"].dt.year==2024].reset_index(drop=True),d[d["日付"].dt.year==2025].reset_index(drop=True)]
def matrix(d):
    return d[FEATURES].astype(np.float32)
def target(d):
    return d["着順"].le(3).to_numpy(dtype=int)
def coherent(d,p):
    codes,_=pd.factorize(d["レースID"],sort=False)
    n=int(codes.max())+1;z=logit(np.asarray(p))
    lo=np.full(n,-40.);hi=np.full(n,40.)
    for _ in range(45):
        mid=(lo+hi)/2
        total=np.bincount(codes,weights=sigmoid(z+mid[codes]),minlength=n)
        low=total<3
        lo=np.where(low,mid,lo);hi=np.where(low,hi,mid)
    out=sigmoid(z+((lo+hi)/2)[codes])
    require(np.max(np.abs(np.bincount(codes,weights=out,minlength=n)-3))<1e-6,"top3 total")
    return out
def constructors():
    return {
      "logistic":make_pipeline(StandardScaler(),LogisticRegression(C=.1,max_iter=200,random_state=SEED)),
      "lightgbm":lgb.LGBMClassifier(n_estimators=200,num_leaves=15,min_child_samples=200,learning_rate=.03,reg_lambda=10,n_jobs=2,random_state=SEED,verbosity=-1,deterministic=True,force_col_wise=True),
      "xgboost":xgb.XGBClassifier(n_estimators=200,max_depth=4,min_child_weight=30,learning_rate=.03,reg_lambda=10,tree_method="hist",n_jobs=2,random_state=SEED,verbosity=0),
      "catboost":catboost.CatBoostClassifier(iterations=200,depth=5,learning_rate=.03,l2_leaf_reg=10,thread_count=2,random_seed=SEED,verbose=False,allow_writing_files=False)}
def race_weights(d,mask):
    c=pd.Series(d["レースID"].to_numpy()[mask])
    return 1/c.map(c.value_counts()).to_numpy(dtype=float)
def simplex(P,y,w):
    w=w/w.sum()
    def obj(a):return np.sum(w*(P@a-y)**2)
    def jac(a):return 2*P.T@(w*(P@a-y))
    n=P.shape[1]
    r=minimize(obj,np.ones(n)/n,jac=jac,bounds=[(0,1)]*n,constraints=[{"type":"eq","fun":lambda a:a.sum()-1,"jac":lambda a:np.ones(n)}],method="SLSQP",options={"ftol":1e-12,"maxiter":300})
    require(r.success and np.isfinite(r.x).all() and abs(r.x.sum()-1)<1e-7,"stacker optimization failed")
    a=np.maximum(r.x,0);return a/a.sum()
def score(d,p,mask):
    y=target(d)[mask];p=np.clip(p[mask],1e-9,1-1e-9);w=race_weights(d,mask);w/=w.sum()
    return {"races":int(d.loc[mask,"レースID"].nunique()),"horses":int(mask.sum()),"hits":int(y.sum()),"brier":float(np.sum(w*(p-y)**2)),"logloss":float(np.sum(w*(-y*np.log(p)-(1-y)*np.log(1-p))))}
def compare(d,preds):
    o=d["単勝オッズ"].to_numpy(dtype=float)
    masks={"all":np.ones(len(d),dtype=bool),"10to50":(o>=10)&(o<50),"20plus":o>=20,"50plus":o>=50}
    out={}
    for band,mask in masks.items():
        out[band]={name:score(d,p,mask) for name,p in preds.items()}
    return out
def main():
    p=argparse.ArgumentParser();p.add_argument("--history",type=Path,default=ROOT/"production/production_history.parquet");p.add_argument("--output",type=Path,required=True);args=p.parse_args()
    out=args.output;out.mkdir(parents=True,exist_ok=True)
    d,inventory=prepare(args.history);train,val,test=split(d)
    require(all(len(x)>5000 for x in (train,val,test)),"insufficient split")
    require(train["日付"].max()<val["日付"].min() and val["日付"].max()<test["日付"].min(),"date overlap")
    counts={k:{"horses":len(x),"races":x["レースID"].nunique(),"first":str(x["日付"].min().date()),"last":str(x["日付"].max().date())} for k,x in (("train",train),("validation",val),("holdout",test))}
    print("MULTIMODEL_DATA",json.dumps({"inventory":inventory,"splits":counts}),flush=True)
    pv={"market":val["market_top3"].to_numpy()};pt={"market":test["market_top3"].to_numpy()}
    models=constructors()
    for name,m in models.items():
        m.fit(matrix(train),target(train))
        pv[name]=coherent(val,m.predict_proba(matrix(val))[:,1])
        pt[name]=coherent(test,m.predict_proba(matrix(test))[:,1])
        # Save the <=2023 model, not a claimed production refit.
        joblib.dump(m,out/(name+"-through2023.joblib"))
        print("MULTIMODEL_FIT",name,json.dumps(compare(test,{name:pt[name]})),flush=True)
    V=np.column_stack([pv[n] for n in NAMES]);T=np.column_stack([pt[n] for n in NAMES])
    masks={"all":np.ones(len(val),dtype=bool),"longshot10to50":val["単勝オッズ"].between(10,50,inclusive="left").to_numpy()}
    weights={}
    for name,mask in masks.items():
        a=simplex(V[mask],target(val)[mask],race_weights(val,mask))
        weights[name]=dict(zip(NAMES,a.tolist()))
        pv["stack_"+name]=V@a;pt["stack_"+name]=T@a
    pv["equalAI"]=V[:,1:].mean(axis=1);pt["equalAI"]=T[:,1:].mean(axis=1)
    # fixed equal market/AI combination is a comparator, not a selected policy.
    pv["marketHalf"]=.5*V[:,0]+.5*pv["equalAI"];pt["marketHalf"]=.5*T[:,0]+.5*pt["equalAI"]
    result={"researchOnly":True,"productionChanged":False,"promotionApproved":False,"historySHA256":hashlib.sha256(args.history.read_bytes()).hexdigest(),"inventory":inventory,"splits":counts,
        "modelFeatures":FEATURES,"packages":{"numpy":np.__version__,"pandas":pd.__version__,"lightgbm":lgb.__version__,"xgboost":xgb.__version__,"catboost":catboost.__version__},
        "validationWeights":weights,"validation":compare(val,pv),"holdout":compare(test,pt),
        "limitations":["Closing odds only; not genuine T10.","2025 is a chronological model holdout, not a pristine project-wide test.","2026 excluded from fit, tuning and this comparison.","No ROI inference, wager selection, production change or automatic promotion."]}
    (out/"comparison.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    print("MULTIMODEL_RESULT",json.dumps(result,ensure_ascii=False,allow_nan=False),flush=True)
if __name__=="__main__":main()
