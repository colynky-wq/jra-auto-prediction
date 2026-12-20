"""Supplementary checks for EM-09. These specifications follow the main comparison."""
import em09 as e
from scipy.optimize import linear_sum_assignment
import numpy as np
import pandas as pd
import json

def match(d,label,move=False):
    # One-to-one within market rank and field band, then closest support.
    big=label=='popular'
    a,b=('rider','both') if big else ('horse','neither')
    flag=d.rank_market<=3 if big else d.rank_market>=6
    g=d[flag&d.category.isin([a,b])].copy()
    g['field']=np.select([g.n<=12,g.n<=15],[0,1],default=2)
    g=g.sort_values(['dt','rid','num']).reset_index(drop=True)
    pairs=[]
    for _,p in g.groupby(['rank_market','field']):
        u=p[p.category==a];v=p[p.category==b]
        if not len(u) or not len(v):continue
        dist=abs(u.share.to_numpy()[:,None]-v.share.to_numpy()[None,:])
        row,col=linear_sum_assignment(np.where(dist<=.005,dist,1e6))
        pairs.extend((u.index[i],v.index[j]) for i,j in zip(row,col) if dist[i,j]<=.005)
    if not pairs:return dict(n=0)
    i,j=zip(*pairs)
    x=g.loc[list(i)].reset_index(drop=True);y=g.loc[list(j)].reset_index(drop=True)
    assert len(set(i+j))==2*len(pairs)
    assert (x.field==y.field).all() and (x.rank_market==y.rank_market).all()
    assert abs(x.share-y.share).max()<=.005
    if move:
        def counts(q):
            return dict(n=len(q),support=float(q.share.mean()),improved=int(sum(q.final_rank<q.rank_market)),
                        top5=int(sum(q.final_rank<=5)),wins=int(q.won.sum()),pod=int(q.pod.sum()))
        return dict(n=len(x),a=counts(x),b=counts(y))
    return dict(n=len(x),mean_abs_gap=float(abs(x.share-y.share).mean()),a=e.stats(x),b=e.stats(y),
                win=float((x.won-y.won).mean()),pod=float((x.pod-y.pod).mean()))

def drift(d):
    x=d.copy()
    price=1/x.odds
    x['final']=price/price.groupby(x.rid).transform('sum')
    x['final_rank']=x.odds.groupby(x.rid).rank(method='min')
    out={'matched_move':match(x,'long',move=True)}
    for label,mask,groups in [('long',x.rank_market>=6,['horse','neither']),('popular',x.rank_market<=3,['rider','both'])]:
        out[label]={}
        for k in groups:
            g=x[mask&(x.category==k)]
            out[label][k]=dict(n=len(g),support=float(g.share.mean()),final=float(g.final.mean()),improved=int(sum(g.final_rank<g.rank_market)),top5=int(sum(g.final_rank<=5)))
    return out

def morning(early):
    am=pd.concat([early['other_am'],early['matched_am']],ignore_index=True)
    assert not am.duplicated(['rid','num']).any()
    dates=sorted(am.dt.unique())
    results=[]
    for day in dates[5:]:
        tr=e.Model(am[am.dt<day]);te=e.Model(am[am.dt==day])
        assert max(tr.date)<min(te.date) and not set(tr.df.rid)&set(te.df.rid)
        data={};weights={}
        for label,k in [('market',1),('horse',3),('four',5)]:
            w=tr.fit(k)
            data[label]=te.report(w);weights[label]=w.tolist()
        results.append([te.date,dict(day=str(day)[:10],n=len(te.n),train=len(tr.n),weights=weights),data])
    metrics={k:{col:np.concatenate([entry[2][k][col] for entry in results]) for col in results[0][2][k]} for k in ['market','horse','four']}
    d=np.concatenate([r[0] for r in results])
    out=dict(n=len(d),days=[r[1] for r in results],scores={k:{c:float(v.mean()) for c,v in x.items()} for k,x in metrics.items()})
    out['four_minus_market']={k:e.em08.bootstrap(v-metrics['market'][k],d) for k,v in metrics['four'].items()}
    return out

def run(raw):
    out={}
    d=e.classify(raw)
    for yr in [2025,2026]:
        q=d[d.dt.dt.year==yr]
        out[str(yr)]={k:match(q,k) for k in ['long','popular']}
    early={k:e.classify(f) for k,f in e.em08.early_frames(raw).items()}
    out['morning']=morning(early)
    out['drift']={k:drift(f) for k,f in early.items()}
    return out
if __name__=='__main__':
    print(json.dumps(run(e.features()[0]),indent=2,allow_nan=False))
