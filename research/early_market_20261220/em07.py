"""EM-07. Frozen equal-weight historical comparison plus EM-06 result reconciliation."""
import json, math, subprocess
from pathlib import Path
from collections import Counter
import numpy as np
import pandas as pd
from scipy.stats import binomtest
import em05,em06,em06_depth

def ranking(p,k):
    k=min(len(p),k)
    cutoff=np.sort(p)[-k]
    share=(k-int(sum(p>cutoff)))/int(sum(p==cutoff))
    return (p>cutoff).astype(float)+(p==cutoff)*share

def score(p,y,price):
    assert np.all(p>0) and abs(p.sum()-1)<1e-7 and y.sum()==1
    a=ranking(p,1)
    return dict(top1=float(a@y),top3=float(ranking(p,3)@y),top5=float(ranking(p,5)@y),
                brier=float(np.mean((p-y)**2)),loss=float(-math.log(p@y)),
                approx_roi=float(a@(y*np.rint(price*100))))
def forecasts(before,model):
    market=1/np.array(before,float)
    market=market/market.sum()
    assert np.isfinite(model).all() and min(model)>0 and abs(model.sum()-1)<1e-7
    return {'market':market,'ai':model,'mixed':(market+model)*.5}

def evaluation(r,q,old):
    order=sorted(em05.odds(r));rows=old.loc[order]
    h={i['number']:i for i in q['horses']}
    assert len(old)==len(h)==len(order) and set(old.index)==set(order)
    assert rows.nm.tolist()==[h[i]['name'] for i in order] and set(rows.dt)=={r['raceDate']}
    y=np.array([int(h[i]['finishPosition']==1) for i in order])
    price=np.array([h[i]['finalOdds'] for i in order])
    assert np.array_equal(rows.pos1.values,y) and np.array_equal(rows.odds.values,price)
    p=forecasts([em05.odds(r)[i] for i in order],rows.win.to_numpy())
    s={k:score(x,y,price) for k,x in p.items()}
    s['day']=r['raceDate']
    s['change3']=float(abs(ranking(p['market'],3)-ranking(p['mixed'],3)).sum()/2)
    return s
def uncertainty(x,days):
    d=np.unique(days,return_inverse=True)[1].ravel()
    totals=np.bincount(d,weights=x);num=np.bincount(d)
    take=np.random.default_rng(20261220).integers(0,len(num),size=(10000,len(num)))
    vals=totals[take].sum(1)/num[take].sum(1)
    return dict(delta=float(x.mean()),day_interval=np.quantile(vals,[.025,.975]).tolist(),
                leave_one_day_out=((sum(totals)-totals)/(sum(num)-num)).tolist())
def group(rows):
    days=[i['day'] for i in rows]
    out={'n':len(rows),'days':len(set(days)),'changed3':sum(r['change3']>0 for r in rows)}
    for k in ['market','ai','mixed']:
        a=pd.DataFrame([i[k] for i in rows])
        out[k]=dict(mean=a.mean().to_dict(),sum=a[['top1','top3','top5','approx_roi']].sum().to_dict())
    for col in ['top1','top3','top5','brier','loss']:
        d=np.array([i['mixed'][col]-i['market'][col] for i in rows])
        out['delta_'+col]=uncertainty(d,days)
        if col in ('top3','top5'):
            out['changes_'+col]=dict(gain=float(sum(d[d>0])),lost=float(-sum(d[d<0])),
                                tied_boundary=int(sum((abs(d)>0)&(abs(d)<1))),
                                counts={str(k):int(v) for k,v in Counter(d).items()})
            if np.all(np.isin(d,[-1,0,1])) and any(d):
                out['changes_'+col]['paired_p']=binomtest(int(sum(d>0)),int(sum(d!=0))).pvalue
    out['daily']={day:{'n':days.count(day),**{k:sum(i[k]['top3'] for i in rows if i['day']==day) for k in ('market','ai','mixed')}} for day in sorted(set(days))}
    return out

def study():
    raw={};prior,am=em06_depth.history(raw)
    assert len(prior)==79 and len(am)==299
    hist=pd.read_csv('em02_link.csv',dtype={'rid':str})
    assert not hist.duplicated(['rid','num']).any()
    old={k:g.set_index('num') for k,g in hist.groupby('rid')}
    labels={'evening':(set(prior),'prior'),'matched_am':(set(prior),'am'),'other_am':(set(am)-set(prior),'am')}
    out={}
    for name,(ids,slot) in labels.items():
        out[name]=group([evaluation(*raw[i][slot],old[i]) for i in sorted(ids)])
    assert labels['other_am'][0].isdisjoint(labels['evening'][0])
    return out

def fetch(path,manifest,sha):
    for root in ['em07_input','em06_input']:
        f=Path(root)/path
        if f.exists():
            b=f.read_bytes()
            if em05.e.blob(b)==sha:return json.loads(b)
    b=subprocess.check_output(['git','show',manifest['rev']+':'+path])
    assert em05.e.blob(b)==sha
    return json.loads(b)
def settle():
    meta=em05.e.read('em07_manifest.json');path='reports/20261220/ResultData.json'
    old=em06.result_map(em06.fetch(path));new=em06.result_map(fetch(path,meta,meta['result']))
    rid='202609050612'
    assert new.keys()-old.keys()=={rid} and not old.keys()-new.keys()
    def key(x):return sorted((h['number'],h['name'],h['finishPosition'],h['resultStatus'],h['finalOdds'],h['popularity']) for h in x['horses'])
    assert all(key(new[i])==key(r) for i,r in old.items())
    z=em06.batches();night=em06.merge([z[k] for k in [17316179131,17316924852,17317074517]])
    assert night.keys()<=new.keys()
    a,ex=em06.evaluate(night,new)
    a19,_=em06.evaluate(em06.merge([z[k] for k in [17243378802,17244968418,17245589077]]),em06.result_map(em06.fetch('reports/20261219/ResultData.json',em05.MAIN,'90dcd672b5c71707225917e276e9e21dbfd1e19b')))
    uniq={i:s for i,s in a.items() if s['fav'] is not None}
    rows={k:em06_depth.metrics(night[k][3],new[k]) for k in a}
    final={k:em06.score({i['number']:1/i['finalOdds'] for i in new[k]['horses']},new[k],{i['number']:-i['popularity'] for i in new[k]['horses']}) for k in a}
    result=dict(shared=len(old),new_result=len(new),excluded=ex,d20=em06.pair(a,final),
                d20_all=em06.summarize(a),pooled=em06.summarize(uniq|a19),depth=em06_depth.summarize(rows),
                concentration=em06_depth.concentration(rows))
    winner=next(h for h in new[rid]['horses'] if h['finishPosition']==1)
    o=em05.odds(night[rid][3])
    result['last']=dict(number=winner['number'],name=winner['name'],popularity=winner['popularity'],night_rank=1+sum(v<o[winner['number']] for v in o.values()))
    payouts={}
    for path,sha in meta['files'].items():
        obj=fetch(path,meta,sha);p=Path(path);k=p.stem;kind=p.parent.name
        assert k in obj['sourceURL'] and k in new
        cut=1 if kind=='win' else 3 if new[k]['fieldSize']>=8 else 2
        paid={int(num):val for num,val in obj['payouts'].items()}
        assert paid.keys()=={i['number'] for i in new[k]['horses'] if (i['finishPosition'] or 99)<=cut}
        assert all(isinstance(i,int) and i>=100 for i in paid.values())
        payouts.setdefault(k,{})[kind]=paid
    assert all(set(g)=={'win','place'} for g in payouts.values())
    live,ai,_=em06.late(new)
    same=sorted(k for k in payouts if k in uniq and k in live and k in ai and live[k]['fav'] and ai[k]['fav'])
    def summary(scores,ids):
        stats=dict(n=len(ids))
        for kind in ['win','place']:
            pay=[payouts[i][kind].get(scores[i]['fav'],0) for i in ids]
            if kind=='win':assert all(p==scores[i]['payout'] for p,i in zip(pay,ids))
            stats[kind]=dict(hits=sum(v>0 for v in pay),gross=sum(pay),roi=sum(pay)/len(ids))
        return stats
    result['payments']=dict(n=len(payouts),night_only=summary(uniq,sorted(uniq.keys()&payouts.keys())),common={label:summary(scores,same) for label,scores in [('night',uniq),('live',live),('ai',ai)]})
    result['night_live']=em06.pair(a,live)
    return result
if __name__=='__main__':
    print(json.dumps(dict(update=settle(),comparison=study()),allow_nan=False,indent=2))
