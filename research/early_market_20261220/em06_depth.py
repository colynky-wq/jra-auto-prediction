"""Additional descriptive analysis of fixed shortlist depth. No model fitting."""
from pathlib import Path
from statistics import mean
import json,subprocess
import em06 as v
import em05 as m

def member(scores,k,num):
    s=scores[num]
    return min(1,max(0,(k-sum(a<s for a in scores.values()))/sum(a==s for a in scores.values())))
def metrics(r,q):
    price=m.odds(r)
    winner=next(i['number'] for i in q['horses'] if i['finishPosition']==1)
    rank={i['number']:i['finalOdds'] for i in q['horses']}
    assert rank.keys()==price.keys()
    fav=m.leaders(rank)
    shares=sorted([1/x for x in price.values()],reverse=True)
    out={'size':len(price),'mass3':sum(shares[:3])/sum(shares)}
    for k in (1,3,4,5,6):
        out['winner'+str(k)]=member(price,k,winner)
        out['fav'+str(k)]=mean(member(price,k,i) for i in fav)
        out['final'+str(k)]=member(rank,k,winner)
        out['random'+str(k)]=min(1,k/len(price))
    return out
def summarize(group):
    if not group:return {}
    a=list(group.values())
    return dict(n=len(a),avg={k:mean(i[k] for i in a) for k in a[0]})
def history(raw_pairs=None):
    labels=m.e.read('em03_result.json')['inputs']
    prior={};am={}
    for a in m.e.read('em03_manifest.json'):
        d=a['day']
        if d=='20261212':continue
        first=a['bucket']=='prior'
        path=Path(a['file'])
        raw=path.read_bytes() if path.exists() else subprocess.check_output(['git','show',a['rev']+':'+a['path']])
        assert m.e.blob(raw)==a['blob']
        part=json.loads(raw)['snapshots']['previous_evening' if first else 'morning']
        cap=m.stamp(part['capturedAtJST']);saved=m.stamp(a['date'])
        midnight=m.stamp(d+'T00:00:00+09:00')
        assert cap<=saved
        if first:assert saved<midnight and cap.date()==(midnight-m.timedelta(days=1)).date() and cap.hour>=20
        else:assert midnight<=cap and saved<midnight+m.timedelta(hours=9)
        p='reports/'+d+'/ResultData.json'
        b=Path(p).read_bytes() if Path(p).exists() else subprocess.check_output(['git','show','52844ccf73f77b01a4453a2d9a480617c386f020:'+p])
        assert m.e.blob(b)==labels[d]
        results=m.result_map(json.loads(b))
        for r in part['races']:
            rid=r['raceID'];q=results.get(rid)
            if m.validate(r,q):continue
            assert saved<min(m.post(q),m.post(r))
            if any(not h['finalOdds'] or h['finalOdds']<1 for h in q['horses']):continue
            if sum(h['finishPosition'] in [1,2,3] for h in q['horses'])!=3:continue
            target=prior if first else am
            assert rid not in target
            target[rid]=metrics(r,q)
            if raw_pairs is not None:raw_pairs.setdefault(rid,{})['prior' if first else 'am']=(r,q)
    assert len(prior)==79 and len(am)==299 and prior.keys()<=am.keys()
    return prior,am
def current():
    z=v.batches()
    r19=m.result_map(v.fetch('reports/20261219/ResultData.json',m.MAIN,'90dcd672b5c71707225917e276e9e21dbfd1e19b'))
    r20=m.result_map(v.fetch('reports/20261220/ResultData.json'))
    def extract(batch,results):
        return {k:metrics(r,results[k]) for k,(_,_,t,r) in batch.items() if not m.validate(r,results.get(k)) and t<m.post(results[k])}
    n19=extract(v.merge([z[k] for k in [17243378802,17244968418,17245589077]]),r19)
    n20=extract(v.merge([z[k] for k in [17316179131,17316924852,17317074517]]),r20)
    return n19,n20
def restricted(first,second,q):
    # Treat all possible tied-boundary subsets as equally likely.
    from itertools import combinations
    a=m.odds(first);b=m.odds(second)
    assert a.keys()==b.keys()
    winner=next(i['number'] for i in q['horses'] if i['finishPosition']==1)
    cut=sorted(a.values())[min(5,len(a))-1]
    base=[k for k in a if a[k]<cut];boundary=[k for k in a if a[k]==cut]
    sims=[]
    for subset in combinations(boundary,min(5,len(a))-len(base)):
        kept=base+list(subset)
        sims.append(member({k:b[k] for k in kept},3,winner) if winner in kept else 0)
    return dict(first3=member(a,3,winner),updated3=member(b,3,winner),
                first5=member(a,5,winner),narrow_to3=mean(sims))
def paired_update(raw):
    prior={k:restricted(r['prior'][0],r['am'][0],r['am'][1]) for k,r in raw.items() if 'prior' in r}
    z=v.batches();night=v.merge([z[k] for k in [17316179131,17316924852,17317074517]])
    am=v.merge([z[17336428662],z[17337139686]])
    results=m.result_map(v.fetch('reports/20261220/ResultData.json'))
    live,_,_=v.late(results)
    am2={};live2={}
    for k,(_,_,_,r) in night.items():
        q=results.get(k)
        if m.validate(r,q):continue
        if k in am and not m.validate(am[k][3],q):
            am2[k]=restricted(r,am[k][3],q)
        if k in live:
            p=v.fetch('reports/20261220/all_bet_v1/win/'+k+'.json')['prediction']
            live2[k]=restricted(r,p,q)
    return {name:summarize(g) for name,g in [('prior_am',prior),('night_am',am2),('night_live',live2)]}
def concentration(g):
    # Fixed majority threshold; test candidate coverage, not betting performance.
    result={}
    for key,high in [('below_half',False),('at_least_half',True)]:
        subset=[i for i in g.values() if (i['mass3']>=.5)==high]
        if not subset:continue
        result[key]=dict(n=len(subset),size=mean(i['size'] for i in subset),
                         avg_mass=mean(i['mass3'] for i in subset),
                         cover3=sum(i['winner3'] for i in subset),cover5=sum(i['winner5'] for i in subset),
                         uniform=mean(i['random3'] for i in subset))
    # Restrict to common field sizes. Weight each size by its smaller group.
    matched=[]
    for n in sorted({v['size'] for v in g.values()}):
        sub=[[v['winner3'] for v in g.values() if v['size']==n and (v['mass3']>=.5)==high] for high in (False,True)]
        if all(sub):matched.append([n,min(map(len,sub)),mean(sub[0]),mean(sub[1])])
    if matched:
        w=sum(x[1] for x in matched)
        result['balanced_by_size']=dict(details=matched,weight=w,low=sum(x[1]*x[2] for x in matched)/w,high=sum(x[1]*x[3] for x in matched)/w)
    return result
def run():
    raw={};prior,am=history(raw);n19,n20=current()
    groups={'evening':prior,'am_matched':v.subset(am,prior),'am':am,'night19':n19,'night20':n20,'night':n19|n20}
    return {k:summarize(g) for k,g in groups.items()}|paired_update(raw)|{"concentration":{k:concentration(g) for k,g in groups.items()}}
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
