"""Exploratory transfer of pre-race features to early support shares, with refits."""
import em02 as e
import json,contextlib,sys
import numpy as np
import em06_depth,em05
from em07_models import paired
from em07 import ranking
from pathlib import Path

def run():
    with contextlib.redirect_stdout(sys.stderr):d=e.features()
    train=d.dt.dt.year<=2024
    a=e.Fields(d[train].reset_index(drop=True))
    b=e.Fields(d[d.dt.dt.year==2026].reset_index(drop=True))
    assert len(a.n)==22110 and a.df.dt.max()<b.df.dt.min()
    ids={b.df.rid.iloc[j]:i for i,j in enumerate(b.starts)}
    cols=sum(e.groups.values(),[])
    mat=d[cols].to_numpy(dtype=float,na_value=np.nan)
    mu=np.nanmean(mat[train],axis=0);sd=np.nanstd(mat[train],axis=0)
    x=np.column_stack([np.clip(np.nan_to_num((mat-mu)/sd),-5,5),np.isnan(mat).astype(float)])
    names=np.array(cols+[c+'_NA' for c in cols])
    active=x[train].std(0)>1e-9
    x=x[:,active];names=names[active]
    tx=x[train];vx=x[d.dt.dt.year==2026]
    pred={}
    old=json.loads(Path('em02_result.json').read_text())
    for drop in ['none',*e.groups]:
        keep=np.array([key.removesuffix('_NA') not in e.groups.get(drop,[]) for key in names])
        coef=e.fit(np.ascontiguousarray(tx[:,keep]),a,'pop')
        p=b.prob(vx[:,keep]@coef)
        pred[drop]=p
        assert abs(b.scores(p)['marketCE'].mean()-old['scores']['2026']['pop_'+drop]['marketCE'])<1e-8
        print(drop,file=sys.stderr,flush=True)
    raw={};prior,am=em06_depth.history(raw)
    def compare(group,slot):
        obs=[];days=[]
        for rid in sorted(group):
            r,q=raw[rid][slot];o=em05.odds(r)
            ix=ids[rid];sl=slice(b.starts[ix],b.starts[ix]+b.n[ix])
            nums=b.df.num.iloc[sl].tolist()
            assert set(nums)==set(o) and len(nums)==len(o)
            assert b.df.nm.iloc[sl].tolist()==[{h['number']:h['name'] for h in r['horses']}[num] for num in nums]
            z=1/np.array([o[n] for n in nums]);z/=z.sum()
            row={}
            for name,p in pred.items():
                row[name]=[-z@np.log(p[sl]),ranking(z,1)@ranking(p[sl],1),ranking(z,1)@ranking(p[sl],3)]
            row['uniform']=[np.log(len(nums)),1/len(nums),3/len(nums)]
            days.append(r['raceDate']);obs.append(row)
        scores={k:np.array([r[k] for r in obs]) for k in obs[0]}
        return {'n':len(group),'scores_ce_top1_top3':{k:v.mean(0).tolist() for k,v in scores.items()},
                'removed_minus_full_ce':{k:paired(v[:,0]-scores['none'][:,0],days) for k,v in scores.items() if k!='none'}}
    return {'evening':compare(prior,'prior'),'matched_am':compare(prior,'am'),'other_am':compare(set(am)-set(prior),'am')}
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
