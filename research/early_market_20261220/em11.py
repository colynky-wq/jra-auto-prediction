"""Research-only early shortlist and payout replay. Prepare em11_local.csv first."""
import os
for k in ['OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS']:os.environ[k]='1'
import pandas as pd,numpy as np
from pathlib import Path
from itertools import combinations
from collections import Counter,defaultdict
import subprocess,hashlib,json
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression

def load():
    x=pd.read_csv('em11_local.csv',dtype={'rid':str},float_precision='round_trip')
    assert not x.duplicated(['rid','slot','num']).any()
    assert x.groupby('slot').rid.nunique().to_dict()=={'prior':79,'am':299}
    assert np.allclose(x.groupby(['rid','slot']).share.sum(),1)
    return x.sort_values(['dt','startTime','rid','num'])

def git_data(rev,path,sha):
    raw=subprocess.check_output(['git','show',rev+':'+path])
    assert hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()==sha
    return raw
def extract(meta):
    wide={};trio={}
    for day,(sha,n,_) in meta['index'].items():
        data=json.loads(git_data(meta['rev'],f'reports/{day}/WideValidation.json',sha))['races']
        assert len(data)==n
        for r in data:
            assert r['raceID'] not in wide
            wide[r['raceID']]=[r['raceDate'],r['venue'],r['raceNumber'],
              [[v['number1'],v['name1'],v['number2'],v['name2'],v['hit'],v['payoutPer100Yen']] for v in r['pairs'] if v['hit'] or v['payoutPer100Yen']]]
    for path,sha in meta['trio'].items():
        trio[Path(path).stem]=git_data(meta['rev'],path,sha).decode()
    return dict(wide=wide,trio=trio)
def payouts(x,prefix='em11'):
    meta=json.loads(Path(prefix+'_manifest.json').read_text())
    path=Path(prefix+'_cache.json')
    a=json.loads(path.read_text()) if path.exists() else extract(meta)
    signature=hashlib.sha256(json.dumps(a,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    assert meta['extract_sha256']==signature
    assert len(a['wide'])==sum(t[1] for t in meta['index'].values())
    for f,sha in meta['trio'].items():
        raw=a['trio'][Path(f).stem].encode()
        assert hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()==sha
    out={};ex={}
    for rid,g in x[x.slot=='am'].groupby('rid'):
        if rid not in a['wide'] or rid not in a['trio']:
            ex[rid]='missing_both' if rid not in a['wide'] and rid not in a['trio'] else ('missing_wide' if rid not in a['wide'] else 'missing_trio')
            continue
        q=g.iloc[0];names=dict(zip(g.num,g.nm));top=tuple(sorted(g.num[g.pod==1]))
        assert len(top)==3 and g.won.sum()==1
        date,venue,race,winning=a['wide'][rid]
        assert (date,venue,race)==(q['dt'],q.venue,q.raceNumber)
        pairs={}
        for i,na,j,nb,hit,pay in winning:
            assert names[i]==na and names[j]==nb and hit and type(pay)==int and pay>=100
            pairs[tuple(sorted([i,j]))]=pay
        assert set(pairs)==set(combinations(top,2)) and len(winning)==3
        doc=json.loads(a['trio'][rid]);key=''.join('%02d'%i for i in top)
        assert rid in doc['sourceURL'] and set(doc['payouts'])=={key}
        pay=doc['payouts'][key];assert type(pay)==int and pay>=100
        out[rid]=(pairs,{top:pay})
    return out,ex

def order(g):
    return g.sort_values(['share','num'],ascending=[False,True]).num.tolist()
def choices(g):
    a=order(g);s=a[:5]
    h=g[(g.rank_market>=6)&(g.category=='horse')].sort_values(['hr','share','num'],ascending=[True,False,True])
    if len(h) and (g.share==g.share.nlargest(5).iloc[-1]).sum()==1:s=s[:4]+[int(h.num.iloc[0])]
    k=int(g.size_adapt.iloc[0])
    return {'fixed5':a[:5],'swap':s,'adaptive':a[:k],**{'fixed'+str(i):a[:i] for i in [3,4,6,7]}}
def tickets(seq,mode):
    assert len(seq)==len(set(seq)) and len(seq)>=3
    pool=sorted([seq[0],seq[1],seq[-1]] if mode=='budget400' else seq)
    pairs=[] if mode=='trio' else list(combinations(pool,2))
    triples=[] if mode=='wide' else list(combinations(pool,3))
    return pairs,triples
def settle(picks,pay):
    stake=100*sum(map(len,picks))
    gross=sum(p.get(z,0) for c,p in zip(picks,pay) for z in c)
    return stake,gross
def stats(rows):
    if not rows:return {'n':0}
    stake=np.array([r[2] for r in rows]);gross=np.array([r[3] for r in rows])
    j=gross.argmax();cash=np.r_[0,np.cumsum(gross-stake)]
    daily=defaultdict(lambda:[0,0])
    for d,_,a,b in rows:daily[d][0]+=a;daily[d][1]+=b
    return dict(n=len(rows),stake=int(sum(stake)),gross=int(sum(gross)),net=int(cash[-1]),
        roi=float(100*gross.sum()/stake.sum()),hit=int(sum(gross>0)),black=int(sum(gross>stake)),
        trigami=int(sum((gross>0)&(gross<stake))),even=int(sum(gross==stake)),max_gross=int(gross[j]),
        ex_max_roi=float(100*(gross.sum()-gross[j])/(stake.sum()-stake[j])) if len(rows)>1 else None,
        drawdown=int(max(np.maximum.accumulate(cash)-cash)),daily=dict(daily))
def change(u,v):
    assert [(r[0],r[1]) for r in u]==[(r[0],r[1]) for r in v]
    p=stats(u);q=stats(v)
    daily={d:int(b-a-(p['daily'][d][1]-p['daily'][d][0])) for d,(a,b) in q['daily'].items()}
    a=np.array(list(p['daily'].values()));b=np.array(list(q['daily'].values()))
    ix=np.random.default_rng(20261220).integers(len(a),size=(10000,len(a)))
    def roi(z):
        u=z[ix].sum(1)
        return 100*u[:,1]/u[:,0]
    return dict(net=q['net']-p['net'],daily_net=daily,roi_delta=q['roi']-p['roi'],roi_band=np.quantile(roi(b)-roi(a),[.025,.975]).tolist(),
        black_gain=sum(int(r[3]>r[2] and t[3]<=t[2]) for t,r in zip(u,v)),
        black_loss=sum(int(t[3]>t[2] and r[3]<=r[2]) for t,r in zip(u,v)))
def overnight(g,prior):
    q=prior.loc[g.num].to_numpy()
    p=g.share.to_numpy()
    assert len(g)==len(prior) and min(q)>0
    plus=p*(p/q)**.25
    return dict(morning=p,evening=q,momentum=plus/plus.sum(),average=(p+q)*.5)
def review(x,pay,ex,slot):
    ps={rid:g.set_index('num').share for rid,g in x[x.slot=='prior'].groupby('rid')}
    g0=x[x.slot==('prior' if slot=='prior' else 'am')]
    logs=defaultdict(lambda:defaultdict(list));pred=defaultdict(list);unavailable=Counter()
    depth=defaultdict(list);num=0
    for rid,g in g0.groupby('rid',sort=False):
        if slot=='move' and rid not in ps:continue
        num+=1;date=g.dt.iloc[0]
        winners=set(g.num[g.won==1])
        if slot=='move':
            scores=overnight(g,ps[rid])
            seqs={}
            for label,s in scores.items():
                ids=g.num.to_numpy()[np.lexsort((g.num.to_numpy(),-s))]
                seqs[label]=ids[:5].tolist()
                y=g.won.to_numpy()
                pred[label].append((date,float(-np.log(s@y)),float(((s-y)**2).mean()),*[int(bool(winners&set(ids[:k]))) for k in [1,3,5]]))
        else:
            seqs=choices(g)
            bucket='high' if g.share.nlargest(3).sum()>=.5 else 'low'
            depth[bucket].append([len(seqs['adaptive']),int(bool(winners&set(seqs['fixed5']))),int(bool(winners&set(seqs['adaptive'])))])
        if rid not in pay:unavailable[ex[rid]]+=1;continue
        for label,seq in seqs.items():
            for mode in ['wide','trio','mix','budget400']:
                logs[mode][label].append((date,rid,*settle(tickets(seq,mode),pay[rid])))
    ref='morning' if slot=='move' else 'fixed5'
    out=dict(eligible=num,unavailable=dict(unavailable),verified=num-sum(unavailable.values()))
    for bucket,v in depth.items():
        a=np.array(v);out[bucket]=dict(n=len(a),mean_slots=float(a[:,0].mean()),base=int(a[:,1].sum()),adaptive=int(a[:,2].sum()))
    for mode,d in logs.items():
        out[mode]={k:stats(v) for k,v in d.items()}
        out[mode]['vs_ref']={k:change(d[ref],v) for k,v in d.items() if k!=ref}
    for label,v in pred.items():
        a=np.array([r[1:] for r in v]);out.setdefault('scores',{})[label]=dict(loss=float(a[:,0].mean()),brier=float(a[:,1].mean()),hits=a[:,2:].sum(0).astype(int).tolist())
    return out

def forecast(x):
    g=x[(x.slot=='am')&(x.rank_market>=6)].copy()
    full=x[x.slot=='am']
    g['up']=g.rank_market>full.odds.groupby(full.rid).rank(method='min').loc[g.index]
    g['logit']=np.log(g.share/(1-g.share))
    days=sorted(g.dt.unique());reports=[]
    for day in days[5:]:
        train=g[g.dt<day];test=g[g.dt==day].copy()
        assert train.dt.max()<day and not set(train.rid)&set(test.rid)
        for label,cols in [('base',['logit']),('plus',['logit','hr','jr','lastgap','meanfin'])]:
            a=train[cols];b=test[cols]
            median=a.median()
            def design(q):return np.column_stack([q.fillna(median),q.isna().astype(int)])
            clf=make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1000,tol=1e-9))
            clf.fit(design(a),train.pod);test[label]=clf.predict_proba(design(b))[:,1]
        reports.append(test)
    y=pd.concat(reports)
    def info(t):
        if not len(t):return dict(n=0)
        out=dict(n=len(t),races=t.rid.nunique(),pod=int(t.pod.sum()),wins=int(t.won.sum()),up=int(t.up.sum()))
        for label in ['base','plus']:
            p=t[label];top=t.sort_values([label,'num'],ascending=[False,True]).drop_duplicates('rid')
            out[label]=dict(expected=float(p.sum()),brier=float(((p-t.pod)**2).mean()),top_pod=int(top.pod.sum()),top_win=int(top.won.sum()))
        delta=(t.plus-t.pod)**2-(t.base-t.pod)**2
        by=delta.groupby(t.dt).agg(['sum','count']).to_numpy()
        ix=np.random.default_rng(20261220).integers(len(by),size=(10000,len(by)))
        sums=by[ix].sum(1)
        out['delta']=float(delta.mean());out['band']=np.quantile(sums[:,0]/sums[:,1],[.025,.975]).tolist()
        return out
    cand=y[y.category=='horse']
    return dict(days=days[5:],all=info(y),candidate=info(cand),risen_later=info(cand[cand.up]),not_risen=info(cand[~cand.up]),daily={k:info(v) for k,v in cand.groupby('dt')})
def run():
    x=load()
    pay,ex=payouts(x)
    return dict(forecast=forecast(x),**{s:review(x,pay,ex,s) for s in ['am','prior','move']})
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
