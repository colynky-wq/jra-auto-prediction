"""Retrospective assessment of the morning favorite. See EM04_PLAN.md."""
import sys, json, hashlib, subprocess
from pathlib import Path
from datetime import datetime,timedelta,timezone
from collections import Counter
import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
here=Path(__file__).resolve().parent
root=Path(sys.argv[1] if len(sys.argv)>1 else '.')
def blob(b):return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def read(file):return json.loads(Path(file).read_bytes())
def make_rows():
    labels=read(here/'em03_result.json')['inputs']
    hist=pd.read_csv('em02_link.csv',dtype={'rid':str})
    hmap={rid:x.set_index('num') for rid,x in hist.groupby('rid')}
    rows=[];ex=Counter()
    for v in read(here/'em03_manifest.json'):
        if v['bucket']!='am':continue
        d=v['day'];dest=Path(v['file'])
        b=dest.read_bytes() if dest.exists() else subprocess.check_output(['git','-C',str(root),'show',v['rev']+':'+v['path']])
        assert blob(b)==v['blob']
        s=json.loads(b)['snapshots']['morning']
        zone=timezone(timedelta(hours=9))
        cap=datetime.fromisoformat(s['capturedAtJST']).astimezone(zone)
        saved=datetime.fromisoformat(v['date']).astimezone(zone)
        assert cap<=saved and cap.strftime('%Y%m%d')==saved.strftime('%Y%m%d')==d and saved.hour<9
        data=(root/'reports'/d/'ResultData.json').read_bytes()
        assert blob(data)==labels[d]
        results={q['raceID']:q for q in json.loads(data)}
        for r in s['races']:
            rid=r['raceID'];q=results[rid];a=r['horses'];h=q['horses']
            assert all(r[k]==q[k] for k in ['raceNumber','venue','raceDate'])
            assert all(saved<datetime.fromisoformat(x['raceDate']+'T'+x['startTime']+':00+09:00') for x in (q,r))
            ids=lambda hs:sorted((i['number'],i['name']) for i in hs)
            if ids(a)!=ids(h) or len(h)!=q['fieldSize']:ex['field']+=1;continue
            if any(not i['finalOdds'] or i['finalOdds']<1 or (i['finishPosition'] is None and i['resultStatus'] not in ['中止','失格']) for i in h):ex['nonstarter_or_incomplete']+=1;continue
            podium=[i['number'] for i in h if i['finishPosition'] in (1,2,3)]
            winners=[i['number'] for i in h if i['finishPosition']==1]
            if len(podium)!=3 or len(winners)!=1:ex['podium']+=1;continue
            old=hmap[rid]
            assert len(old)==len(h) and all(old.loc[i['number'],'nm']==i['name'] and old.loc[i['number'],'odds']==i['finalOdds'] and old.loc[i['number'],'dt']==q['raceDate'] and old.loc[i['number'],'pos1']==(i['number'] in winners) for i in h)
            ranked=sorted(a,key=lambda i:i['odds'])
            shares=1/np.array([i['odds'] for i in ranked],float)
            assert np.all(np.isfinite(shares)) and np.all(shares>0)
            shares/=shares.sum()
            if shares[0]==shares[1] or sum(old.win==old.win.max())!=1:ex['tie']+=1;continue
            top=ranked[0]['number']
            rows.append(dict(rid=rid,day=d,num=top,agree=int(top==old.win.idxmax()),pod=int(top in podium),win=int(top in winners),p=shares[0],second=shares[1],n=len(h),top2=sorted(i["number"] for i in h if i["finishPosition"] in (1,2)),podium=sorted(podium)))
    df=pd.DataFrame(rows).sort_values(['day','rid']).reset_index(drop=True)
    assert df.rid.is_unique
    return df,dict(ex)
def summary(x):
    return dict(n=len(x),win=int(x.win.sum()),pod=int(x.pod.sum()),winRate=float(x.win.mean()),podRate=float(x.pod.mean()))
def split(x):return {str(k):summary(g) for k,g in x.groupby('agree')}
def design(x):
    return np.column_stack([np.ones(len(x)),x.agree,x.p,x.second,x.n])
def adjusted(x,y):
    return float(np.linalg.lstsq(design(x),x[y],rcond=None)[0][1])
def match(x):
    a=x[x.agree==1];b=x[x.agree==0]
    dif=np.abs(a[['p','second','n']].values[:,None,:]-b[['p','second','n']].values[None,:,:])/[.02,.02,2]
    ok=(dif<=1).all(2)
    i,j=linear_sum_assignment(np.where(ok,dif.sum(2),1e6))
    use=ok[i,j];A=a.iloc[i[use]];B=b.iloc[j[use]]
    assert A.rid.is_unique and B.rid.is_unique
    return {'agree':summary(A),'differ':summary(B),'mean_abs_differences':dif[i[use],j[use]].mean(0)*[.02,.02,2],
            'discordant_podium':[int(sum(A.pod.values>B.pod.values)),int(sum(A.pod.values<B.pod.values))]}
def fit(x,y,cols):
    return make_pipeline(StandardScaler(),LogisticRegression(C=1,solver='lbfgs',tol=1e-10,max_iter=1000)).fit(x[cols],x[y])
def freeze(m,cols):
    z,l=m.steps[0][1],m.steps[1][1]
    return dict(columns=cols,mean=z.mean_,sd=z.scale_,coef=l.coef_[0],intercept=float(l.intercept_[0]))
def rolling(df,y):
    days=sorted(df.day.unique());out=[];frozen={}
    for d in days[5:]:
        train=df[df.day<d];t=df[df.day==d]
        assert train.day.max()<t.day.min() and set(train.rid).isdisjoint(t.rid)
        part={'day':d,'n':len(t)}
        for name,cols in [('market',['p','second','n']),('plus',['p','second','n','agree'])]:
            m=fit(train,y,cols);p=m.predict_proba(t[cols])[:,1]
            part[name]=float(np.mean((t[y]-p)**2))
            if d==days[-1]:frozen[name]=freeze(fit(df,y,cols),cols)
        out.append(part)
    a=pd.DataFrame(out);delta=a.plus-a.market
    take=np.random.default_rng(20261220).integers(0,len(a),size=(10000,len(a)))
    sims=(delta*a.n).values[take].sum(1)/a.n.values[take].sum(1)
    return dict(n=int(a.n.sum()),daily=out,base=np.average(a.market,weights=a.n),plus=np.average(a.plus,weights=a.n),
                days_better=int(sum(delta<0)),difference=np.average(delta,weights=a.n),day_bootstrap=np.quantile(sims,[.025,.975]),frozen=frozen)
def payout(df):
    inv=read(here/'em04_inventory.json');cached=read('cached_payouts.json') if Path('cached_payouts.json').exists() else {}
    paid=[];ex=Counter()
    for r in df.itertuples():
        h=inv.get(r.day,{}).get(r.rid)
        if not h:ex['missing']+=1;continue
        raw=cached[r.rid].encode() if r.rid in cached else (root/'reports'/r.day/'all_bet_payouts_v1/place'/(r.rid+'.json')).read_bytes()
        assert blob(raw)==h
        data=json.loads(raw)
        payouts={int(k):v for k,v in data['payouts'].items()}
        if r.rid not in data['sourceURL'] or sorted(payouts)!=(r.podium if r.n>=8 else r.top2) or len(payouts)!=(3 if r.n>=8 else 2) or not all(isinstance(k,int) and k>=100 for k in payouts.values()):
            ex['unverified']+=1;continue
        paid.append(dict(day=r.day,agree=r.agree,n=r.n,pay=payouts.get(r.num,0)))
    p=pd.DataFrame(paid)
    def stats(t):
        return dict(n=len(t),hits=int(sum(t.pay>0)),stake=100*len(t),gross=int(t.pay.sum()),roi=float(t.pay.mean()),roi_zeroing_largest=float((t.pay.sum()-t.pay.max())/len(t)))
    return dict(excluded=dict(ex),overall=stats(p),eight_plus={str(k):stats(g) for k,g in p[p.n>=8].groupby('agree')},by_group={str(k):stats(g) for k,g in p.groupby('agree')})
def json_default(v):
    if hasattr(v,'tolist'):return v.tolist()
    raise TypeError(type(v))
def main():
    df,ex=make_rows()
    assert len(df)==292 and ex['tie']==7 and df.day.nunique()==11
    res=dict(excluded=ex,groups=split(df),daily={d:split(g) for d,g in df.groupby('day')},matched=match(df))
    for y in ['win','pod']:
        res[y]={'adjusted':adjusted(df,y),'leave_one_day_out':{d:adjusted(df[df.day!=d],y) for d in df.day.unique()},'rolling':rolling(df,y)}
    if '--no-payout' not in sys.argv:res['place']=payout(df)
    print(json.dumps(res,ensure_ascii=False,indent=2,default=json_default,allow_nan=False))
if __name__=='__main__':main()
