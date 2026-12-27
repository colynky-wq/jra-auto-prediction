"""Read back race-level ledgers. Resample by race day without tuning cutoffs."""
from pathlib import Path
import numpy as np
import pandas as pd


def report():
    path=Path(__file__).resolve().parent
    f=pd.concat([pd.read_csv(p) for p in sorted(path.glob('win_20*.csv'))],ignore_index=True)
    f['year']=f.day.str[:4]
    if f.id.duplicated().any() or len(f)!=955:
        raise ValueError('unexpected entries')
    x=f.ev1.ge(1)
    y=f.ev2.ge(1)
    n=x.astype(int)+y.astype(int)
    pay=(x*f.firstPaid+y*f.secondPaid)*6/n
    if not n.eq(f['count']).all() or not pay.eq(f.returnYen).all():
        raise ValueError('selected ticket mismatch')
    rows=[]
    for name,t in [('all',f),('first',f[x&~y]),('second',f[y&~x]),('dual',f[x&y]),
                   *[(year,g) for year,g in f[x&y].groupby('year')]]:
        h=t.copy()
        h['hit']=h.returnYen.gt(0).astype(int)
        h['diff']=h.hit-h.marketHits
        h['n']=1
        daily=h.groupby('day')[['diff','n']].sum().to_numpy()
        rng=np.random.default_rng(20261213)
        samples=daily[rng.integers(len(daily),size=(5000,len(daily)))].sum(1)
        low,high=np.percentile(100*samples[:,0]/samples[:,1],[2.5,97.5])
        rows.append(dict(group=name,races=len(t),hits=h.hit.sum(),firstHits=h.firstPaid.gt(0).sum(),
                    expected=h.expectedHits.sum(),market=h.marketHits.sum(),diffPP=h['diff'].mean()*100,
                    lo=low,hi=high,firstROI=h.firstPaid.mean(),roi=h.returnYen.mean()/6))
    pd.DataFrame(rows).to_csv(path/'selection.csv',index=False,float_format='%.6f')


if __name__=='__main__':
    report()
