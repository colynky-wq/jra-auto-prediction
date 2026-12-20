"""Replay the two frozen EM-02 conditional logits. Run from research dir, with the EM-02 inputs as argv[1]."""
import em02
import em04_freeze as freeze
import numpy as np
import pandas as pd
import json,contextlib,sys
from pathlib import Path
from scipy.stats import binomtest

def paired(v,d):
    ix=np.unique(d,return_inverse=True)[1].ravel()
    sums=np.bincount(ix,weights=v);n=np.bincount(ix)
    take=np.random.default_rng(20261220).integers(0,len(n),size=(10000,len(n)))
    q=sums[take].sum(1)/n[take].sum(1)
    return dict(days=len(n),delta=float(np.mean(v)),band=np.quantile(q,[.025,.975]).tolist())
def analyze(data,pop,win):
    f=em02.Fields(data.reset_index(drop=True))
    def single(p):return f.total(f.top(p,1)>0)==1
    ai=f.top(win,1);pr=f.top(pop,1)
    use=single(pop)&single(win)
    agree=use&(f.total(ai*pr)>0)
    diff=use&~agree
    def stats(t):
        out=dict(n=int(t.sum()),days=len(np.unique(f.days[t])))
        for key,x in [('pop',pr),('win',ai)]:
            mask=t[f.idx]&(x>0)
            gross=np.rint(f.df.odds.values[mask]*100)*f.win[mask]
            out[key]=dict(wins=int(sum(f.win[mask])),podium=int(sum(f.df.pos.values[mask]<=3)),favorite=float(f.total(x*f.top(f.market,1))[t].sum()),approx_roi=float(gross.mean()))
        return out
    a=stats(diff);hw=a['win']['wins'];hp=a['pop']['wins']
    a['win_paired_p']=binomtest(hw,hw+hp).pvalue
    for label,y in [('win',f.win),('favorite',f.top(f.market,1)),('podium',(f.df.pos.values<=3).astype(float))]:
        a[label+'_difference']=paired(f.total((ai-pr)*y)[diff],f.days[diff])
    return dict(n=len(use),tie=int((~use).sum()),same=stats(agree),different=a,
                all_pop=em02.means(f.scores(pop)),all_win=em02.means(f.scores(win)))
def run():
    with contextlib.redirect_stdout(sys.stderr):raw=em02.features()
    pos=em02.db.sql("select rid,num,coalesce(pos,99) as pos from f where ok and dt>=date '2025-01-01' order by dt,rid,num").df()
    mod=json.loads(Path('em04_frozen.json').read_bytes())['horse_model']
    old=json.loads(Path('em02_result.json').read_bytes())
    df=raw.loc[raw.dt.dt.year>=2025].reset_index(drop=True)
    assert set(df.dt.dt.year)=={2025,2026}
    assert (pos.rid==df.rid).all() and (pos.num==df.num).all() and ((pos.pos==1)==df.won).all()
    df['pos']=pos.pos
    scores={}
    for target in ['pop','win']:
        scores[target]=freeze.score(df,dict(mod,coefficients=old['coefficients'][target])).to_numpy()
    rows={}
    for key in ['2025','2026','all']:
        use=np.ones(len(df),dtype=bool) if key=='all' else df.dt.dt.year.to_numpy()==int(key)
        rows[key]=analyze(df[use],scores['pop'][use],scores['win'][use])
        if key!='all':
            for t in ['pop','win']:
                for k,v in old['scores'][key][t+'_none'].items():
                    assert abs(rows[key]['all_'+t][k]-v)<1e-9,(key,t,k)
    assert rows['all']['n']==6076
    return rows
if __name__=='__main__':print(json.dumps(run(),allow_nan=False,indent=2))
