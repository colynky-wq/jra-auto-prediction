"""Read-only audit of the shared-entry cohort; compare same-budget alternatives."""
from pathlib import Path
import ast
import sys
import pandas as pd
import numpy as np
from research_longshot_joint import audit_table,write
from research_longshot_second import sample_ci

def check(path):
    d=pd.read_csv(path/'shared.csv',dtype={'id':str}).set_index('id')
    f=pd.concat([pd.read_csv(p,dtype={'id':str}) for p in sorted((path.parent/'longshot_joint_20261213').glob('win_20*.csv'))])
    f=f.set_index('id',verify_integrity=True).loc[d.index]
    if not f.returnYen.eq(d.combined).all() or not f.day.eq(d.day).all():
        raise ValueError('previous win ledger mismatch')
    if any(tuple(sorted(n for n,e in [(r.first,r.ev1),(r.second,r.ev2)] if e>=1))!=ast.literal_eval(d.at[r.Index,'fullPicks']) for r in f.itertuples()):
        raise ValueError('previous selection mismatch')
    if len(d)!=582:
        raise ValueError('unexpected count')
    rows=[]
    for tag,part in [('all',f),('single',f[f['count']==1]),('dual',f[f['count']==2]),
                     ('early',f[f.day<'2025']),('late',f[f.day>='2025'])]:
        excess=100*((part.returnYen>0).astype(float)-part.marketHits)
        lo,hi=sample_ci(part.day,excess.to_numpy()[:,None])[:,0]
        for label,values in [('rule',part.returnYen),('first',6*part.firstPaid),
                             ('equal',3*(part.firstPaid+part.secondPaid)),
                             ('weighted',5*part.firstPaid+part.secondPaid)]:
            item=audit_table(part,values,tag+'_'+label,6*part.firstPaid)
            if label=='rule':
                item.update(expected=part.expectedHits.sum(),market=part.marketHits.sum(),
                        excess=excess.mean(),excessLow=lo,excessHigh=hi)
            rows.append(item)
    write(rows,path/'allocation.csv')

if __name__=='__main__':
    check(Path(__file__).resolve().parent)
