"""EM-05, read-only post hoc comparisons. Requires em02_link.csv from EM-02.
Run from the research directory with python em05.py <52844cc checkout>.
"""
import json, subprocess, zipfile, hashlib
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd
from scipy.stats import binomtest
import em04 as e

JST=timezone(timedelta(hours=9))
MAIN="b78df283fa58d5000598c01a53c9991054e542e1"
def stamp(s):
    x=datetime.fromisoformat(s.replace('Z','+00:00'))
    assert x.tzinfo is not None
    return x.astimezone(JST)
def post(r):
    return stamp(r['raceDate']+'T'+r['startTime']+'+09:00')
def roster(r):
    ids=sorted((h['number'],h['name']) for h in r['horses'])
    assert len(ids)>1 and len(set(i for i,n in ids))==len(ids) and all(n and i>0 for i,n in ids)
    return ids
def result_map(data):
    out={r['raceID']:r for r in data}
    assert len(data)==len(out)
    return out
def validate(r,q):
    if not q:return 'no_result'
    assert all(r[k]==q[k] for k in ['raceID','raceNumber','venue','raceDate'])
    if roster(r)!=roster(q) or q['fieldSize']!=len(q['horses']):return 'field'
    if any((i['finishPosition'] is None and i['resultStatus'] not in ['中止','失格']) for i in q['horses']):return 'scratch_or_incomplete'
    if sum(i['finishPosition']==1 for i in q['horses'])!=1:return 'winner'
def timing(r,provider):
    f=r['winOddsFreshness']
    assert f['sourceProvider']==provider and f['freshnessStatus']=='verified_within_30m'
    src,recv=map(stamp,(f['sourceUpdatedAtJST'],f['receivedAtJST']))
    age=(recv-src).total_seconds()
    assert 0<=age<=1800 and abs(age-f['sourceAgeSecondsAtReceipt'])<.002
    return src,recv
def odds(r):
    out={h['number']:h['odds'] for h in r['horses']}
    assert len(out)==len(roster(r)) and all(np.isfinite(x) and x>=1 for x in out.values())
    return out
def leaders(o):
    return sorted(n for n,x in o.items() if x==min(o.values()))
def early():
    fp=Path('em05_input/20261219.json')
    raw=fp.read_bytes() if fp.exists() else subprocess.check_output(['git','-C',str(e.root),'show',MAIN+':reports/20261219/ResultData.json'])
    assert e.blob(raw)=='90dcd672b5c71707225917e276e9e21dbfd1e19b'
    results=result_map(json.loads(raw))
    attempts=defaultdict(list)
    for a in sorted(e.read('em05_artifacts.json'),key=lambda x:x['created']):
        z=Path('em05_input')/(str(a['id'])+'.zip')
        assert 'sha256:'+hashlib.sha256(z.read_bytes()).hexdigest()==a['digest']
        with zipfile.ZipFile(z) as archive:
            j=json.loads(archive.read('EarlyPredictionData.json'))
        d=j['raceDate'];s=j['snapshots']['morning']
        cap=stamp(s['capturedAtJST']);save=stamp(a['created'])
        cutoff=stamp(d+'T09:00:00+09:00')
        assert cap<=save and cap.date()==save.date()==cutoff.date() and d.replace('-','') in a['name']
        ids=[r['raceID'] for r in s['races']+s['failedRaces']]
        assert len(set(ids))==len(ids)==s['expectedRaceCount']
        assert all(f['reason']=='win_odds_source_stale_over_30m' for f in s['failedRaces'])
        batch={}
        for r in s['races']:
            src,recv=timing(r,'netkeiba_api')
            assert recv<=cap<=save<post(r) and r['raceDate']==d
            rid=r['raceID'];top=leaders(odds(r))
            batch[rid]=(r,src,recv,save,top,a['id'])
        attempts[d].append((set(ids),save,cutoff,batch))
    days={}
    for d,chunks in attempts.items():
        seen={};byid={};late={};obs=Counter();first={};progress=[]
        for ids,save,cutoff,batch in chunks:
            assert ids==chunks[0][0]
            for rid,row in batch.items():
                r,src,recv,_,top,aid=row
                assert roster(r)==seen.setdefault(rid,roster(r))
                if save<=cutoff:
                    first.setdefault(rid,row)
                    obs[rid]+=1
                    if rid not in byid or (src,recv)>byid[rid][1:3]:byid[rid]=row
                else:late[rid]=row
            if save<=cutoff:progress.append(len(first))
        def evaluate(records):
            cnt=Counter();details=[]
            for rid,(r,src,recv,save,top,aid) in sorted(records.items()):
                cnt['records']+=1
                cnt['within30_at_09']+=int(0<=(cutoff-src).total_seconds()<=1800)
                details.append([rid,aid,src.isoformat(),recv.isoformat(),top,len(r['horses'])])
                if d!='2026-12-19':continue
                q=results.get(rid);reason=validate(r,q)
                if reason:cnt[reason]+=1;continue
                assert save<post(q)
                if len(top)!=1:cnt['tie']+=1;continue
                bynum={h['number']:h for h in q['horses']}
                h=bynum[top[0]]
                cnt['usable']+=1;cnt['wins']+=int(h['finishPosition']==1)
                cnt['podiums']+=int(h['finishPosition'] in (1,2,3))
                cnt['final_first']+=int(h['popularity']==1)
                assert sorted(v['popularity'] for v in bynum.values())==list(range(1,len(bynum)+1))
                final_rank=next(v['popularity'] for v in bynum.values() if v['finishPosition']==1)
                cnt['final_top1_win']+=int(final_rank==1)
                cnt['final_top3_win']+=int(final_rank<=3)
                cnt['random_top3_expected']+=3/len(bynum)
                o=odds(r)
                best3=sorted(o.values())[2]
                n_lower=sum(x<best3 for x in o.values())
                n_equal=sum(x==best3 for x in o.values())
                winner=next(k for k,v in bynum.items() if v['finishPosition']==1)
                cnt['both_top3_clear']+=int(o[winner]<=best3 and final_rank<=3 and n_lower+n_equal==3)
                cnt['third_boundary_ties']+=int(n_lower+n_equal>3)
                cnt['winner_in_first3']+=int(o[winner]<best3)+int(o[winner]==best3)*(3-n_lower)/n_equal
                cnt['winner_in_first3_min']+=int(o[winner]<best3 or (o[winner]==best3 and n_lower+n_equal==3))
                cnt['winner_in_first3_max']+=int(o[winner]<=best3)
            return dict(counts=dict(cnt),records=details)
        def paired(a,b):
            paired_ids=[rid for rid in sorted(a.keys()&b.keys()) if len(a[rid][4])==len(b[rid][4])==1
                        and not validate(a[rid][0],results.get(rid)) and not validate(b[rid][0],results.get(rid))]
            return dict(n=len(paired_ids),stable=sum(a[r][4]==b[r][4] for r in paired_ids),
                        earlier=evaluate({r:a[r] for r in paired_ids})['counts'],later=evaluate({r:b[r] for r in paired_ids})['counts'])
        days[d]=dict(expected=len(ids),runs=[(t.isoformat(),len(b)) for _,t,_,b in chunks],
                     cumulative=progress,first=evaluate(first),night_morning=paired(byid,late) if late else None,
                     repeated=sum(v>1 for v in obs.values()),primary=evaluate(byid),late=evaluate(late),union=len(set(byid)|set(late)))
    return days

def resample(df,cols):
    g=df.groupby('day')[cols].agg(['sum','count'])
    idx=np.random.default_rng(20261220).integers(0,len(g),size=(20000,len(g)))
    sims=[]
    for c in cols:
        y=g[c]['sum'].to_numpy()[idx].sum(1);n=g[c]['count'].to_numpy()[idx].sum(1)
        sims.append(np.divide(y,n,out=np.full_like(y,np.nan,dtype=float),where=n>0))
    interval=lambda x:np.nanquantile(x,[.025,.975])
    return dict(days=len(g),bands={c:interval(v) for c,v in zip(cols,sims)},difference_1_minus_0=interval(sims[1]-sims[0]))

def historical():
    data={};rows=[];ex=Counter()
    for a in e.read('em05_sources.json'):
        p=a['path'];raw=(e.root/p).read_bytes()
        assert e.blob(raw)==a['sha'],p
        data[p]=json.loads(raw)
    results={p.split('/')[1]:result_map(v) for p,v in data.items() if p.endswith('/ResultData.json')}
    for path,v in sorted(data.items()):
        if '/all_bet_v1/win/' not in path:continue
        day=path.split('/')[1];rid=Path(path).stem;r=v['prediction'];q=results[day].get(rid)
        assert v['status']=='ready' and v['apiStatus']=='middle' and v['betType']=='win'
        assert rid==r['raceID'] and rid in v['sourceURL'] and r['raceDate'].replace('-','')==day
        assert 'netkeiba.com/' in v['sourceURL'] and r['winOddsFreshness']['sourceRaceID']==rid
        ts,tr=timing(r,'jra_official_web')
        old=datetime.fromisoformat(v['officialDatetime']).replace(tzinfo=JST);received=stamp(v['receivedAtJST'])
        assert old<=received<=stamp(v['recordedAtJST'])<min(post(r),post(q))
        assert tr<=stamp(r['capturedAtJST'])<=received
        reason=validate(r,q)
        if reason:ex[reason]+=1;continue
        oldodds={int(k):x['low'] for k,x in v['odds'].items()}
        newodds=odds(r)
        assert oldodds.keys()==newodds.keys() and len(oldodds)==len(v['odds'])
        assert all(1<=x['low']==x['high'] for x in v['odds'].values())
        finish={h['number']:h['finishPosition'] for h in q['horses']}
        win={i for i,x in finish.items() if x==1}
        place={i for i,x in finish.items() if x and x<=(3 if len(finish)>=8 else 2)}
        pay={}
        for kind,keys in [('win',win),('place',place)]:
            obj=data.get(f'reports/{day}/all_bet_payouts_v1/{kind}/{rid}.json')
            if not obj:continue
            payout={int(k):v for k,v in obj['payouts'].items()}
            assert rid in obj['sourceURL'] and payout.keys()==keys and all(isinstance(a,int) and a>=100 for a in payout.values())
            pay[kind]=payout
        if len(pay)!=2:ex['incomplete_pay']+=1;continue
        m=lambda x:(post(r)-x).total_seconds()/60
        row=dict(day=day,rid=rid,old_age=m(old)-m(received),new_age=m(ts)-m(tr),old_source=m(old),old_receive=m(received),new_source=m(ts),new_receive=m(tr))
        for name,o in [('old',oldodds),('new',newodds)]:
            top=leaders(o);prob=np.array([1/o[k] for k in sorted(o)])
            prob/=prob.sum()
            row[name+'_brier']=np.mean((prob-np.array([int(k in win) for k in sorted(o)]))**2)
            row[name+'_leader']=top[0] if len(top)==1 else 0
            row[name+'_win']=np.mean([i in win for i in top])
            row[name+'_pod']=np.mean([finish[i] in (1,2,3) for i in top])
            for k in pay:row[name+'_'+k+'pay']=np.mean([pay[k].get(i,0) for i in top])
            won=next(iter(win));better=sum(x<o[won] for x in o.values());tied=sum(x==o[won] for x in o.values())
            row[name+'_cover']=max(0,min(1,(3-better)/tied))
        rows.append(row)
    a=pd.DataFrame(rows)
    assert a.rid.is_unique
    def summary(g):
        out=dict(n=len(g))
        if not len(g):return out
        for c in ['old','new']:
            out[c]={k:float(g[c+'_'+k].sum()) for k in ['win','pod','cover','winpay','placepay']}
            out[c]['brier']=float(g[c+'_brier'].mean())
        return out
    def paired(g):
        same=g[(g.old_leader==g.new_leader)&(g.old_leader!=0)]
        diff=g[(g.old_leader!=g.new_leader)&(g.old_leader*g.new_leader>0)]
        out=dict(all=summary(g),same=summary(same),changed=summary(diff),ties=len(g)-len(same)-len(diff))
        if len(g):
            out['brier_days']=resample(g,['old_brier','new_brier'])
            out['medians']={k:float(g[k].median()) for k in g if k.endswith(('_source','_receive','_age'))}
        for k in ['win','pod']:
            i=int(sum(diff['old_'+k]>diff['new_'+k]));j=int(sum(diff['old_'+k]<diff['new_'+k]))
            out[k+'_discordant']=[i,j,binomtest(i,i+j).pvalue if i+j else None]
        return out
    assert (a.new_age<=30).all()
    return dict(excluded=dict(ex),all=paired(a),over30=paired(a[a.old_age>30]),within30=paired(a[a.old_age<=30]),
                earlier=int(sum(a.old_source>a.new_source)),daily={d:summary(g) for d,g in a.groupby('day')})

def previous():
    df,ex=e.make_rows()
    inv=e.read('em04_inventory.json')
    cached=e.read('cached_payouts.json') if Path('cached_payouts.json').exists() else {}
    rows=[]
    for r in df.itertuples():
        h=inv.get(r.day,{}).get(r.rid)
        if not h:continue
        raw=cached[r.rid].encode() if r.rid in cached else (e.root/'reports'/r.day/'all_bet_payouts_v1/place'/(r.rid+'.json')).read_bytes()
        assert e.blob(raw)==h
        obj=json.loads(raw)
        pay={int(k):v for k,v in obj['payouts'].items()}
        assert r.rid in obj['sourceURL'] and sorted(pay)==(r.podium if r.n>=8 else r.top2)
        rows.append(dict(day=r.day,agree=r.agree,pay=pay.get(r.num,0)))
    p=pd.DataFrame(rows)
    assert len(df)==292 and len(p)==234
    check=e.payout(df)
    for k,g in p.groupby('agree'):
        assert check['by_group'][str(k)]['gross']==g.pay.sum()
    p['same']=p.pay.where(p.agree==1);p['diff']=p.pay.where(p.agree==0)
    loo=[p[p.day!=d][['diff','same']].mean() for d in p.day.unique()]
    return dict(reference=check,bands=resample(p,['diff','same']),omitted_day=np.array(loo),by_day={d:{str(k):[len(g),int(g.pay.sum())] for k,g in x.groupby('agree')} for d,x in p.groupby('day')})
if __name__=='__main__':
    out=early()
    for stats in out.values():
        for slot in ('first','primary','late'):
            stats[slot].pop('records')
    print(json.dumps(dict(early=out,historical=historical(),previous=previous()),default=e.json_default,allow_nan=False,indent=2))
