"""Rank agreement analysis. Reuse EM12 frame and its deterministic tie policy."""
import em12,em12_agreement as match
import pandas as pd,numpy as np,json

def ranked(x):
    t=x.sort_values(['rid','num']).copy()
    assert not t.duplicated(['rid','num']).any()
    t['mr']=t.groupby('rid').share.rank(method='first',ascending=False).astype(int)
    t['ar']=t.groupby('rid').horse_score.rank(method='first',ascending=False).astype(int)
    t['exact']=t.mr==t.ar
    t['high']=t.ar<=3
    t['known']=t.hr.notna()
    t['history_all']=t.groupby('rid').known.transform('all')
    t['total3']=t.rid.map(t[t.mr<=3].groupby('rid').share.sum())
    t['mix']=t.total3<.5
    t['large']=t.n>=14
    t['gap']=np.where(t.lastgap.isna(),'missing',np.where(t.lastgap>=1,'long','short'))
    return t[t.mr<=5].copy()

def desc(g):
    return dict(n=len(g),pod=int(g.pod.sum()),won=int(g.won.sum()),rate=float(g.pod.mean()) if len(g) else None,
        avg_share=float(g.share.mean()) if len(g) else None)
def compare(t,flag):
    a=[];b=[];by={}
    for k,g in t.groupby('mr'):
        u,v=g[g[flag]],g[~g[flag]]
        j,l=match.pairs(u,v)
        assert (abs(j.n-l.n)<=3).all() and (abs(j.share-l.share)<=.03).all()
        by[str(k)]=dict(yes=desc(u),no=desc(v),paired_yes=desc(j),paired_no=desc(l))
        a.append(j);b.append(l)
    u=pd.concat(a,ignore_index=True);v=pd.concat(b,ignore_index=True)
    assert not pd.concat([u,v]).duplicated(['rid','num']).any()
    assert (u.mr==v.mr).all()
    ga=int(sum(u.pod>v.pod));lo=int(sum(u.pod<v.pod))
    return dict(by_rank=by,yes=desc(t[t[flag]]),no=desc(t[~t[flag]]),paired_yes=desc(u),paired_no=desc(v),
        only_yes=ga,only_no=lo,unique_races=len(set(u.rid)|set(v.rid)),delta=(ga-lo)/len(u) if len(u) else None)
def group(x):
    t=ranked(x)
    fav=t[(t.mr==1)&t.exact]
    profiles={k:{str(a):desc(b) for a,b in fav.groupby(k)} for k in ['mix','large','gap','known','history_all','dt']}
    o=dict(favorite=desc(fav),profiles=profiles,nonagree=desc(t[(t.mr==1)&~t.exact]))
    if x.slot.iloc[0]=='prior':
        o['misses']=[dict(day=r.dt,rid=r.rid,venue=r.venue,race=int(r.raceNumber),num=int(r.num),name=r.nm,
            place=int(r.pos),field=int(r.n),share=r.share,total3=r.total3,lastgap=float(r.lastgap) if pd.notna(r.lastgap) else None,
            known=bool(r.known),history_all=bool(r.history_all)) for r in fav[fav.pod==0].itertuples()]
    for k in ['exact','high']:
        other=t[t.mr>=2]
        o[k]=compare(other,k)
        o[k+'_known']=compare(other[other.known],k)
        o[k+'_all_history']=compare(other[other.history_all],k)
    return o

def samples(x):
    p=x[x.slot=='prior'];a=x[x.slot=='am'];idx=a.rid.isin(p.rid)
    return dict(prior=p,matched_am=a[idx],other_am=a[~idx])
def run():
    return {k:group(g) for k,g in samples(em12.load()).items()}
if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False,allow_nan=False,indent=1))
