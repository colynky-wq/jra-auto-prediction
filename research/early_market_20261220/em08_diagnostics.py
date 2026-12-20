"""Supplemental robustness checks. No tuning or production changes."""
import em08 as m
import numpy as np
import pandas as pd
import json

def matched_bootstrap(chosen):
    # Re-estimate common support and weights in every resampled set of dates.
    d,ix=np.unique(chosen.dt.to_numpy(),return_inverse=True)
    code=pd.factorize(chosen.bucket*3+chosen['size'])[0]
    g=chosen.high.to_numpy().astype(int)
    sums=np.zeros((len(d),code.max()+1,2,4))
    np.add.at(sums,(ix,code,g),np.column_stack([np.ones(len(ix)),chosen.won,chosen.error,chosen.gross]))
    def estimate(total):
        freq=total[:,:,:,0]
        w=freq.min(axis=2)
        means=total[:,:,:,1:]/np.maximum(1,freq[:,:,:,None])
        gap=(means[:,:,1,:]-means[:,:,0,:])
        return (gap*w[:,:,None]).sum(axis=1)/w.sum(axis=1)[:,None]
    point=estimate(sums.sum(0)[None])[0]
    rng=np.random.default_rng(20261220)
    weights=rng.multinomial(len(d),np.ones(len(d))/len(d),size=10000)
    sims=np.concatenate([estimate((w@sums.reshape(len(d),-1)).reshape(len(w),*sums.shape[1:])) for w in np.array_split(weights,20)])
    assert np.isfinite(sims).all()
    return {k:dict(point=float(point[i]),band=np.quantile(sims[:,i],[.025,.975]).tolist()) for i,k in enumerate(['win','gap','roi'])}
def audit(r):
    df=r.df; market,mtie=r.top(r.p); high,jtie=r.top(df.j.values)
    ok=market&~(mtie|jtie)[r.ix]
    chosen=df[ok].copy()
    chosen['high']=high[ok];chosen['error']=chosen.won-chosen.share
    chosen['gross']=chosen.won*np.rint(chosen.odds*100)
    chosen['bucket']=np.floor(chosen.share*20+1e-10).astype(int)
    chosen['size']=np.select([chosen.n<=12,chosen.n<=15],[0,1],default=2)
    boot=matched_bootstrap(chosen)
    base=m.favorites(r)
    assert all(abs(boot[k]['point']-base['balance'][k])<1e-10 for k in boot)
    # All riders in the field must have at least one prior observation.
    valid=r.total(df.jwin.isna().to_numpy())==0
    clean=m.Races(df[valid[r.ix]])
    return dict(n=len(r.n),missing_riders=int(df.jwin.isna().sum()),fields_missing=int(sum(~valid)),
                bootstrap=boot,no_missing=m.favorites(clean),no_missing_changes=m.switches(clean)),clean

def drift(am):
    r=m.Races(am);f=r.df
    final=f.odds.rdiv(1.)
    final/=final.groupby(f.rid).transform('sum')
    high,tie=r.top(f.j.values)
    market,mtie=r.top(r.p)
    use=market&~(mtie|tie)[r.ix]
    selected=f[use].copy()
    selected['high']=high[use]
    selected['final']=final[use]
    selected['move']=selected.final-selected.share
    out={}
    for flag,g in selected.groupby('high'):
        out['highest' if flag else 'other']=dict(n=len(g),early=float(g.share.mean()),final=float(g.final.mean()),
            wins=int(g.won.sum()),rise=int(sum(g.move>0)),change=m.bootstrap(g.move.to_numpy(),g.dt.to_numpy()))
    return out

def run():
    d=m.load_rows()
    groups={};clean=[]
    for y in [2025,2026]:
        r=m.Races(d[d.dt.dt.year==y])
        groups[str(y)],g=audit(r);clean.append(g)
    row,s=m.compare(*clean)
    groups['clean_test']=m.pooled([(clean[1].date,row,s)])
    frames=m.early_frames(d)
    groups['drift']={'evening':drift(frames['evening']),'all_am':drift(pd.concat([frames['matched_am'],frames['other_am']]))}
    return groups
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
