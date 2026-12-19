"""Replay archived snapshots committed before local midnight and 09:00 JST."""
from pathlib import Path
from datetime import datetime,timedelta,timezone
import numpy as np, pandas as pd, subprocess, hashlib, sys, json
from collections import Counter
J=timezone(timedelta(hours=9))
root=Path(sys.argv[1] if len(sys.argv)>1 else '.')
here=Path(__file__).resolve().parent
def blob(b):return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def stamp(s):
 x=datetime.fromisoformat(s)
 assert x.tzinfo
 return x.astimezone(J)
def classify(d,cap):
 # Only calendar dates observed in this specific study. Do not generalize special sale schedules.
 if d=='20261212':
  assert cap<stamp('2026-12-11T18:30:00+09:00')
  return 'presale'
 if cap.date()<datetime.strptime(d,'%Y%m%d').date():
  assert d in ('20261024','20261031','20261123')
  assert cap.hour>=20
  return 'prior'
 return 'am'
def weights(p,k):
 a=np.partition(p,-k)[-k]
 return (p>a).astype(float)+(p==a)*(k-int((p>a).sum()))/int((p==a).sum())
def metric(p,y,final,top3):
 p=np.array(p,float);assert np.isfinite(p).all() and min(p)>=0 and p.sum()>0
 p/=p.sum()
 return dict(fav=weights(p,1)@weights(final,1),win=weights(p,1)@y,cover3=weights(p,3)@y,
  pickPodium=weights(p,1)@top3,brier=np.mean((p-y)**2),loss=-np.log(max(p@y,1e-300)))
def summarize(rows,keys):
 return dict(n=len(rows),days=len(set(x['day'] for x in rows)),scores={k:{m:np.mean([x[k][m] for x in rows]) for m in rows[0][k]} for k in keys}) if rows else {'n':0}
def run():
 manifest=json.load(open(here/'em03_manifest.json')); hist=pd.read_csv('em02_link.csv',dtype={'rid':str})
 hmap={rid:r.set_index('num') for rid,r in hist.groupby('rid')}
 by={k:{} for k in ('prior','am','presale')};excluded=Counter();inputs={};times=[]
 for v in manifest:
  day=v['day'];target=datetime.strptime(day,'%Y%m%d').replace(tzinfo=J)
  dest=Path(v['file'])
  raw=dest.read_bytes() if dest.exists() else subprocess.check_output(['git','-C',str(root),'show',v['rev']+':'+v['path']])
  assert blob(raw)==v['blob']
  snap=json.loads(raw)['snapshots']['previous_evening' if v['bucket']=='prior' else 'morning']
  cap=stamp(snap['capturedAtJST']);saved=stamp(v['date'])
  assert cap<=saved<target+timedelta(hours=0 if v['bucket']=='prior' else 9)
  kind=classify(day,cap)
  assert kind!='am' or cap>=target
  file=root/'reports'/day/'ResultData.json';inputs[day]=blob(file.read_bytes())
  res=json.loads(file.read_bytes());result={r['raceID']:r for r in res}
  assert len(result)==len(res)
  times.append([day,kind,cap.isoformat(),saved.isoformat(),len(snap['races'])])
  for r in snap['races']:
   rid=r['raceID'];q=result.get(rid);a=r['horses']
   if not q or not all(q[k]==r[k] for k in ['raceDate','raceNumber','venue']) or r['raceDate']!=target.date().isoformat():excluded['race']+=1;continue
   post=min(stamp(r['raceDate']+'T'+x['startTime']+':00+09:00') for x in (r,q))
   if saved>=post:excluded['late']+=1;continue
   h={x['number']:x for x in q['horses']};nums=[x['number'] for x in a]
   if len(h)!=len(q['horses']) or len(h)!=q['fieldSize'] or len(set(nums))!=len(a) or set(nums)!=set(h) or any(h[x['number']]['name']!=x['name'] for x in a):
    excluded['field']+=1;continue
   b=[h[i] for i in nums]
   if any((x['finishPosition'] is None and x['resultStatus'] not in ('中止','失格')) or not x['finalOdds'] or x['finalOdds']<1 for x in b):excluded['nonstarter_or_incomplete']+=1;continue
   y=np.array([int(x['finishPosition']==1) for x in b]);pod=np.array([int(0<(x['finishPosition'] or 99)<=3) for x in b])
   if y.sum()!=1 or pod.sum()!=3:excluded['podium']+=1;continue
   if any(not x.get('odds') or x['odds']<1 for x in a):excluded['missing']+=1;continue
   if abs(sum(x['aiProbability'] for x in a)-100)>.2:excluded['bad_mass']+=1;continue
   final=1/np.array([x['finalOdds'] for x in b]);ref=1/np.array([x['odds'] for x in a])
   row={'day':day,'lead':(post-saved).total_seconds()/60,'src':bool(r.get('winOddsFreshness'))}
   values=dict(early=ref,earlyAI=[x['aiProbability'] for x in a],final=final)
   histrow=hmap.get(rid)
   if histrow is not None and set(histrow.index)==set(nums):
    old=histrow.loc[nums]
    if old.nm.tolist()==[x['name'] for x in a] and np.array_equal(old.pos1.values,y) and np.allclose(old.odds,1/final) and set(old.dt)=={r['raceDate']}:
     values.update(noCurrent=old.win.values,popModel=old['pop'].values)
     # Exploratory agreement diagnostic. The second ranking is produced without this race's odds.
     row['agreement']='tie' if any((z==z.max()).sum()!=1 for z in [ref,old.win.values]) else ('agree' if ref.argmax()==old.win.values.argmax() else 'differ')
     row['early_share']=float(ref.max()/ref.sum())
     row['second_share']=float(np.sort(ref)[-2]/ref.sum())
     row['field']=len(a)
   row.update({k:metric(p,y,final,pod) for k,p in values.items()})
   assert rid not in by[kind];by[kind][rid]=row
 keys=['early','earlyAI','final']; report={'inputs':inputs,'times':times,'excluded':dict(excluded),'groups':{}}
 for k,rows in by.items():
  matched=[r for r in rows.values() if 'noCurrent' in r]
  report['groups'][k]=dict(all=summarize(list(rows.values()),keys),linked=summarize(matched,keys+['noCurrent','popModel']),sourceTimes=sum(r['src'] for r in rows.values()))
  if matched:
   diag={}
   for g in ['agree','differ','tie']:
    sub=[r for r in matched if r['agreement']==g]
    diag[g]=summarize(sub,['early','noCurrent','final'])
    if sub:diag[g]['avg_early_share']=np.mean([r['early_share'] for r in sub])
   report['groups'][k]['exploratoryAgreement']=diag
   # Exploratory risk difference controlling for normalized top two odds and field size.
   sample=[r for r in matched if r['agreement']!='tie']
   if k=='am':
    X=np.array([[1.,r['agreement']=='agree',r['early_share'],r['second_share'],r['field']] for r in sample])
    days=np.unique([r['day'] for r in sample])
    groups=[np.flatnonzero([r['day']==d for r in sample]) for d in days]
    boot=np.random.default_rng(20261220).integers(len(groups),size=(3000,len(groups)))
    for metric_name in ('win','pickPodium'):
     y=np.array([r['early'][metric_name] for r in sample])
     beta=np.linalg.lstsq(X,y,rcond=None)[0][1]
     coefs=[]
     for b in boot:
      idx=np.concatenate([groups[i] for i in b])
      if np.linalg.matrix_rank(X[idx])==X.shape[1]:
       coefs.append(np.linalg.lstsq(X[idx],y[idx],rcond=None)[0][1])
     diag[metric_name+'_adjusted_difference']=[float(beta),*np.quantile(coefs,[.025,.975]).tolist()]
 paired=sorted(set(by['prior'])&set(by['am']))
 report['paired']={};report['perDay']={}
 for k in ('prior','am'):
  subset=[by[k][i] for i in paired];report['paired'][k]=summarize(subset,keys)
  report['perDay'][k]={day:summarize([r for r in subset if r['day']==day],keys) for day in sorted(set(r['day'] for r in subset))}
 report['pairIDs']=paired
 json.dump(report,open('em03_result.json','w'),indent=2,ensure_ascii=False,allow_nan=False)
 print('excluded',excluded)
 for k,r in report['groups'].items(): print(k,r['all']['n'],r['linked']['n'],r['sourceTimes'])
 print(json.dumps(report['paired']))
if __name__=='__main__':run()
