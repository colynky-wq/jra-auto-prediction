"""EM-06: read-only replay. Run next to em05.py with Python 3.11+ and Git history."""
from pathlib import Path
import json, zipfile, hashlib, subprocess
from collections import Counter
from statistics import mean
from scipy.stats import binomtest
import em05 as m
from em05 import stamp, post, odds, timing, result_map, validate
manifest=m.e.read('em06_manifest.json')
def fetch(path,rev=None,sha=None):
    at=rev or manifest['rev']
    if path=='reports/20261220/ResultData.json' and manifest.get('final'):
        at=manifest['final']['rev'];sha=manifest['final']['blob']
    p=Path('em05_input/20261219.json') if rev else Path('em06_input')/path
    if path=='reports/20261220/ResultData.json' and manifest.get('final'):p=Path('em06_input/final.json')
    raw=p.read_bytes() if p.exists() else subprocess.check_output(['git','show',at+':'+path])
    assert m.e.blob(raw)==(sha or manifest['files'][path])
    return json.loads(raw)
def batches():
    sets={}
    for folder,entries in [('em05_input',m.e.read('em05_artifacts.json')),('em06_input',manifest['artifacts'])]:
        for a in entries:
            path=Path(folder)/(str(a['id'])+'.zip')
            assert 'sha256:'+hashlib.sha256(path.read_bytes()).hexdigest()==a['digest']
            with zipfile.ZipFile(path) as z:j=json.loads(z.read('EarlyPredictionData.json'))
            d=j['raceDate'];snap=j['snapshots']['morning']
            saved=stamp(a['created']);cap=stamp(snap['capturedAtJST'])
            assert cap<=saved and saved.date().isoformat()==d==cap.date().isoformat()
            s={}
            ids=[r['raceID'] for r in snap['races']+snap['failedRaces']]
            assert len(ids)==len(set(ids))==snap['expectedRaceCount']==35
            for r in snap['races']:
                src,recv=timing(r,'netkeiba_api')
                assert r['raceDate']==d and recv<=cap and saved<post(r)
                s[r['raceID']]=(src,recv,saved,r)
            sets[a['id']]=s
    return sets
def merge(xs):
    out={}
    for x in xs:
        for k,row in x.items():
            if k in out:
                assert m.roster(row[3])==m.roster(out[k][3])
                if out[k][:2]>=row[:2]:continue
            out[k]=row
    return out
def score(w,q,order=None):
    by={i['number']:i for i in q['horses']}
    assert w.keys()==by.keys() and min(w.values())>0
    if order is None:order=w
    t=max(order.values());fav=[k for k in order if order[k]==t]
    win=next(k for k in by if by[k]['finishPosition']==1)
    lo=sum(x>order[win] for x in order.values());eq=sum(x==order[win] for x in order.values())
    cover=min(1,max(0,(3-lo)/eq))
    brier=mean((w[k]/sum(w.values())-int(k==win))**2 for k in w)
    assert all(h['finalOdds'] and h['finalOdds']>=1 for h in by.values())
    assert sorted(h['popularity'] for h in by.values())==list(range(1,1+len(w)))
    return dict(fav=fav[0] if len(fav)==1 else None,win=int(win in fav)/len(fav),
                podium=mean(int(by[k]['finishPosition'] in (1,2,3)) for k in fav),
                cover=cover,at3=[int(cover==1),int(cover>0)],brier=brier,
                final_match=mean(int(by[k]['popularity']==1) for k in fav),
                payout=round(100*by[win]['finalOdds'])*int(win in fav)/len(fav),
                uniform=3/len(w))
def by_market(r,q):
    return score({k:1/v for k,v in odds(r).items()},q)
def summarize(a):
    if not a:return dict(n=0)
    x=list(a.values());y=[b['payout'] for b in x];w=sum(b['win'] for b in x)
    return dict(n=len(x),wins=w,podium=sum(b['podium'] for b in x),cover=sum(b['cover'] for b in x),
                limits=[sum(b['at3'][k] for b in x) for k in [0,1]],final_match=sum(b['final_match'] for b in x),
                brier=mean(b['brier'] for b in x),random3=sum(b['uniform'] for b in x),roi=mean(y),
                gross=sum(y),maxpay=max(y),without_largest=(sum(y)-max(y))/len(y))
def subset(a,ids):return {k:a[k] for k in sorted(ids)}
def pair(a,b):
    u=sorted(k for k in a.keys()&b.keys() if a[k]['fav'] and b[k]['fav'])
    if not u:return dict(n=0)
    same=[k for k in u if a[k]['fav']==b[k]['fav']]
    different=[k for k in u if k not in same]
    out=dict(n=len(u),stable=len(same),early=summarize(subset(a,u)),late=summarize(subset(b,u)),
             stable_early=summarize(subset(a,same)),different_early=summarize(subset(a,different)),
             different_late=summarize(subset(b,different)))
    for col in ['win','podium','cover']:
        first=sum(a[k][col]>b[k][col] for k in u);second=sum(a[k][col]<b[k][col] for k in u)
        out[col]=[first,second,binomtest(first,first+second).pvalue if first+second else None]
    return out
def evaluate(records,results):
    ok={};ex=Counter()
    for rid,(_,_,saved,r) in records.items():
        q=results.get(rid);reason=validate(r,q)
        if reason:ex[reason]+=1;continue
        assert saved<post(q)
        ok[rid]=by_market(r,q)
    return ok,dict(ex)
def late(results):
    live={};ai={};log=m.e.read('em06_pre.json');ex=Counter()
    for path in manifest['files']:
        if '/no_current_odds_v1/' not in path:continue
        a=fetch(path);rid=a["raceID"];q=results.get(rid)
        if not q:ex["no_result"]+=1;continue
        v=fetch(path.replace('no_current_odds_v1','all_bet_v1/win'));r=v['prediction']
        assert rid==r['raceID']==Path(path).stem and a['raceDate']==r['raceDate']
        assert a['modelVersion']=='no-current-odds-challenger-v1-20261122' and a['status']=='prospectively_frozen_not_approved'
        assert hashlib.sha256(json.dumps(r,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()==a['sourcePredictionSha256']
        assert a['capturedAtJST']==r['capturedAtJST'] and a['startTime']==r['startTime']
        ts,tr=timing(r,'jra_official_web')
        if rid not in log or not (tr<=stamp(a['capturedAtJST'])<=stamp(a['recordedAtJST'])<=stamp(log[rid]['date'])<min(post(r),post(q))):
            ex['late_or_missing']+=1;continue
        reason=validate(r,q)
        if reason:ex[reason]+=1;continue
        if not (Path('em06_input')/path).exists():
            assert m.e.blob(subprocess.check_output(['git','show',log[rid]['sha']+':'+path]))==manifest['files'][path]
            assert stamp(subprocess.check_output(['git','show','-s','--format=%cI',log[rid]['sha']]).decode().strip())==stamp(log[rid]['date'])
        w={h['number']:h['winPct'] for h in a['candidateHorses']}
        assert len(w)==len(a['candidateHorses']) and abs(sum(w.values())-100)<.05
        live[rid]=by_market(r,q)
        ai[rid]=score(w,q)
    return live,ai,dict(ex)
def main():
    z=batches()
    results19=result_map(fetch('reports/20261219/ResultData.json',m.MAIN,'90dcd672b5c71707225917e276e9e21dbfd1e19b'))
    results20=result_map(fetch('reports/20261220/ResultData.json'))
    n19=merge([z[k] for k in [17243378802,17244968418,17245589077]])
    n20=merge([z[k] for k in [17316179131,17316924852,17317074517]])
    assert len(n19)==len(n20)==35 and max(x[2] for x in n20.values())==stamp('2026-12-20T01:02:05+09:00')
    a19,ex19=evaluate(n19,results19);a20,ex20=evaluate(n20,results20)
    assert not a19.keys()&a20.keys()
    results=results19|results20
    def final(a):
        f={}
        for rid in a:
            q=results[rid]
            f[rid]=score({i['number']:1/i['finalOdds'] for i in q['horses']},q,{i['number']:-i['popularity'] for i in q['horses']})
        return f
    out={}
    for day,a,ex in [('19',a19,ex19),('20',a20,ex20),('pooled',a19|a20,dict(Counter(ex19)+Counter(ex20)))]:
        f=final(a)
        out[day]=dict(exclusions=ex,ties=sum(not x['fav'] for x in a.values()),all_with_split_ties=summarize(a),
                      versus_final=pair(a,f),final_all=summarize(f))
    am1=z[17336428662];am2=z[17337139686];am=merge([am1,am2])
    for label,x in [('0838',am1),('0907',am2),('morning',am)]:
        b,ex=evaluate(x,results20)
        out[label]=dict(available=len(x),excluded=ex,fresh_at_090743=sum(0<=(stamp('2026-12-20T09:07:43+09:00')-v[0]).total_seconds()<=1800 for v in x.values()),versus_night=pair(a20,b))
    live,ai,excluded=late(results20)
    out['live_excluded']=excluded
    out['live']=pair(a20,live)
    out['no_current']=pair(a20,ai)
    out['live_market_vs_no_current']=pair(live,ai)
    return out
if __name__=='__main__':print(json.dumps(main(),indent=2,allow_nan=False))
