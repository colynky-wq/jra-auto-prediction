"""Sensitivity check. Only add verified missing race payouts. Never replace a complete record."""
import json
from itertools import combinations
from pathlib import Path
import em11 as e
import em11_check as ck

def verify(rid,g,doc,wide):
    assert doc['url'].endswith(rid[2:]) and rid==g.rid.iloc[0]
    actual=sorted((int(r.pos),r.num,r.nm) for r in g.itertuples() if r.pod)
    assert actual==sorted(map(tuple,doc['ranks'])),rid
    assert [r[0] for r in actual] in [[1,2,3],[1,2,2],[1,2,3,3]]
    winners={tuple(sorted(i[1] for i in group)) for group in combinations(actual,3)
             if sum(i[0]==3 for i in group)<=1}
    pairs={p for t in winners for p in combinations(t,2)}
    data={tuple(map(int,k.split('-'))):v for k,v in doc['money'].items()}
    assert set(data)==pairs|winners and all(type(i)==int and i>=100 for i in data.values())
    if rid in wide:
        date,venue,race,rows=wide[rid]
        q=g.iloc[0];names=dict(zip(g.num,g.nm))
        assert (date,venue,race)==(q['dt'],q.venue,q.raceNumber)
        assert len(rows)==len(pairs) and {tuple(sorted((i,j))) for i,_,j,*_ in rows}==pairs
        for i,a,j,b,hit,pay in rows:
            assert hit and data[tuple(sorted((i,j)))]==pay and names[i]==a and names[j]==b
    return ({p:data[p] for p in pairs},{p:data[p] for p in winners})

def supplement(x,pay,ex,prefix):
    docs=json.loads(Path('em11_public.json').read_text())
    path=Path(prefix+'_cache.json')
    a=json.loads(path.read_text()) if path.exists() else e.extract(json.loads(Path(prefix+'_manifest.json').read_text()))
    for rid in list(ex):
        assert rid not in pay and rid not in a['trio']
        pay[rid]=verify(rid,x[x.rid==rid],docs[rid],a['wide'])
        del ex[rid]
    assert set(pay)==set(x.rid)

def notes(x):
    out={}
    for slot in ['prior','am']:
        z=x[x.slot==slot].copy()
        z['finalrank']=z.groupby('rid').odds.rank(method='min')
        z['up']=z.finalrank<z.rank_market
        z['first']=z.sort_values(['share','num'],ascending=[False,True]).groupby('rid').cumcount()==0
        a=z[(z.rank_market>=6)&(z.category=='horse')]
        out[slot]={}
        for key,r in [('first',z[z['first']]),('candidate',a),('up',a[a.up]),('rest',a[~a.up])]:
            out[slot][key]=dict(n=len(r),wins=int(r.won.sum()),pod=int(r.pod.sum()),final_first=int((r.finalrank==1).sum()))
    return out

def paired(x,pay):
    prior=x[x.slot=='prior']
    am=x[(x.slot=='am')&x.rid.isin(prior.rid)]
    assert len(am)==len(prior)
    out=dict(am=ck.stress(am,pay),notes=notes(x[x.rid.isin(prior.rid)]))
    rows=[]
    for rid,g in prior.groupby('rid'):
        h=am[am.rid==rid]
        a=e.order(g);b=e.order(h)
        assert set(a)==set(b) and set(g.num[g.won==1])==set(h.num[h.won==1])
        w=int(g.num[g.won==1].iloc[0])
        rows.append([a[0]==b[0],a.index(w)+1,b.index(w)+1,a[0] in set(g.num[g.pod==1]),b[0] in set(h.num[h.pod==1])])
    for same in [True,False]:
        r=[j for j in rows if j[0]==same]
        out['stable' if same else 'switched']=dict(n=len(r),prior_wins=sum(i[1]==1 for i in r),am_wins=sum(i[2]==1 for i in r),
             prior_pod=sum(i[3] for i in r),am_pod=sum(i[4] for i in r))
    for k in [1,3,5]:
        out[str(k)]=dict(gain=sum(a>k>=b for _,a,b,*_ in rows),loss=sum(a<=k<b for _,a,b,*_ in rows),
                         both=sum(a<=k and b<=k for _,a,b,*_ in rows))
    return out

def run():
    x=e.load();pay,ex=e.payouts(x)
    morning=x[x.slot=='am'];prior=x[x.slot=='prior']
    old=set(pay)
    supplement(morning,pay,ex,'em11')
    result={s:e.review(x,pay,ex,s) for s in ['am','prior','move']}
    result['check']=dict(am=ck.stress(morning,pay),prior=ck.stress(prior,pay),
                         added=ck.stress(morning[~morning.rid.isin(old)],pay),**ck.december(supplement))
    result['notes']=notes(x)
    result['paired']=paired(x,pay)
    return result
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
