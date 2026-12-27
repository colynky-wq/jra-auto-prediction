"""Research replay only. No changes to operational predictions."""
import argparse
import ast
import hashlib
import json
from itertools import combinations
from pathlib import Path
import numpy as np
import pandas as pd
import research_longshot_joint as j
from research_longshot_signal import OUT as PRIOR, selected
from research_longshot_scenarios import frozen_coherent_field, odds_underdog
from research_longshot_forward import read, live_inputs, stamp, check_record, digest
from record_longshot_joint import comparison_spec
from research_longshot_wide_coherent import fit
from research_longshot_wide_odds_replay import source_age, prices

OUT=j.ROOT/'wide_agreement_20261213'


def reduced(cache):
    full=pd.read_parquet(cache/'full25.parquet')
    races=j.build_races(full,pd.read_parquet(cache/'pairs25.parquet'))
    if len(races)!=3057 or max(x.day.year for x in races)!=2025:
        raise ValueError('training coverage')
    for race in races:
        race.features[:,3:6]=0.
    model,=fit(races,'coherentV2',[.001])
    for k in ['mean','scale','coefficients']:
        if k=='coefficients' and any(model[k][3:]):
            raise ValueError('unexpected weights')
        model[k]=model[k][:3]
    model['spec']='reduced'
    return model


def pick(field,numbers,base,alt):
    a,i=j.wide_pick(field,numbers,base)
    b,_=j.wide_pick(field,numbers,alt)
    pairs=a['tickets'][:2]
    return dict(tickets=pairs,other=b['tickets'][:2],same=set(pairs)==set(b['tickets'][:2]),
                full=a['enter'],small=b['enter'],chance=a['chance2'],altChance=b['chance2'],
                rel=a['relative2'],altRel=b['relative2']),i[:2]


def metrics(name,f):
    z=f[f.hit.notna()].copy()
    rows=[]
    common=z.full&z.small
    masks={'all':z.full|~z.full,'full':z.full,'smallGate':z.small,'common':common,
           'fullOnly':z.full&~z.small,'smallOnly':z.small&~z.full,'exact':common&z.same,
           'winBoth':z.winBoth,'winAndWide':z.winBoth&z.full}
    for key,mask in masks.items():
        t=z[mask]
        row=dict(group=name,rule=key,n=len(z),entered=len(t),hits=t.hit.sum(),
                 hitPct=100*t.hit.mean(),forecastPct=100*t.chance.mean())
        if 'paid' in f and len(t):
            # Day blocks preserve the covariance with the existing policy.
            if t.paid.isna().any():
                raise ValueError('unsettled payment')
            y=z.paid.where(mask)
            t0=j.audit_table(z,y,key,z.paid.where(z.full))
            for k in ['roi','net','profit','withoutBest','netLessBestDay','roiLow','roiHigh','diffLow','diffHigh']:
                row[k]=t0.get(k)
        rows.append(row)
    return rows


def earlier(args,base,alt):
    def make(rid,day,field,numbers,truth,model,extra):
        p,i=pick(field,numbers,model,alt)
        yield dict(raceID=rid,day=day,hit=int(truth[i].any()),**p)
    t=pd.read_parquet(args.cache/'pairs26.parquet')
    full=pd.read_parquet(args.cache/'full26.parquet')
    rows=[]
    for field in j.build_races(full,t):
        s=t.iloc[field.pair_rows]
        rows.extend(make(s.raceID.iloc[0],str(field.day.date()),field,s[['a','b']].to_numpy(),
                         s.hit.to_numpy(bool),base,None))
    hist=pd.DataFrame(rows)
    _,_,entries=j.frozen_inputs(args)
    # The old replay adds both paid2 and paid3, only the first is used here.
    saved=j.replay(args,entries.assign(id=entries.レースID),None,base,None,forecast_fn=make)
    ref=pd.read_csv(j.REPORT/'wide_ledger.csv',dtype={'raceID':str}).set_index('raceID')
    paid=hist[hist.raceID.isin(ref.index)].copy()
    if (len(hist),len(paid),len(saved))!=(2829,336,79) or set(hist.raceID)&set(saved.raceID):
        raise ValueError('changed coverage')
    shared=set(pd.read_csv(PRIOR/'shared.csv',dtype={'id':str}).id)
    hist['winBoth']=hist.raceID.isin(shared)
    paid['winBoth']=paid.raceID.isin(shared)
    ledger=pd.read_csv(j.REPORT/'win_ledger.csv',dtype={'id':str})
    # Use both models on each archived input, not a match of aggregate counts.
    h=j.prepared(j.prior_features(pd.read_parquet(args.history),entries)).tail(len(entries))
    spec=comparison_spec(True)
    win=win_cards(h,spec)
    prev=ledger[(ledger.group=='saved')&(ledger.model=='combined')]
    if set(prev[prev.ev1.ge(1)|prev.ev2.ge(1)].id)!={k for k,v in win.items() if v['mainWin']}:
        raise ValueError('saved win alignment')
    saved['winBoth']=saved.raceID.map(lambda k:win[k]['winBoth'])
    for name,f in [('paid',paid),('saved',saved)]:
        q=ref.loc[f.raceID].reset_index()
        if (not q.group.eq(name).all() or not np.array_equal(f.day,q.day) or
            not np.array_equal(f.full,q.enter) or not np.array_equal(f.hit,q.hit2) or
            f.tickets.tolist()!=[ast.literal_eval(x)[:2] for x in q.tickets]):
            raise ValueError('reference mismatch')
        f['paid']=3*q.paid2.to_numpy()
        if name=='saved' and not np.array_equal(f.paid,3*f.paid2):
            raise ValueError('saved payout mismatch')
        j.write(f.drop(columns=['paid2','paid3'],errors='ignore'),args.out/(name+'.csv'))
    return metrics('history',hist)+metrics('paid',paid)+metrics('saved',saved)


def win_cards(h,spec):
    rows={}
    for rid,g in h.groupby('id'):
        t=j.predict_frozen(g,spec)
        if len(t):
            t['simple']=j.infer(t.assign(pace=t.market),spec['simple'])
        a,b=selected(t,'combined'),selected(t,'simple')
        rows[rid]=dict(mainWin=a,altWin=b,winBoth=bool(a and b))
    return rows


def today(args,base,alt):
    records=[]
    entries=[]
    spec=comparison_spec(True)
    old=pd.read_csv(PRIOR/'dec13.csv',dtype={'id':str}).set_index('id')
    for p in sorted(args.day13.glob('2026*.json')):
        raw=j.validate_capture(read(p),'2026-12-13')
        race=raw['prediction']
        rid=race['raceID']
        saved=read(args.day13/('top-'+rid+'.json'))
        if rid!=p.stem or raw['longshotFingerprint']!=saved['recordFingerprint']:
            raise ValueError('source identity mismatch')
        horses=sorted(race['horses'],key=lambda h:h['number'])
        dog=odds_underdog([h['popularity'] for h in horses],[h['odds'] for h in horses])
        field,numbers=frozen_coherent_field(race,horses,dog,saved)
        plan,_=pick(field,numbers[field.candidate_edges],base,alt)
        sealed=raw['probabilityCards']['coherentV2/pairRank']['tickets'][:2]
        if plan['tickets']!=[(x['a'],x['b']) for x in sealed]:
            raise ValueError('wrong wide card')
        entries.append(live_inputs(race))
        records.append(dict(raceID=rid,day=race['raceDate'],source=raw['fingerprint'],**plan))
    if len(records)!=34:
        raise ValueError('wrong capture count')
    x=pd.concat(entries,ignore_index=True)
    h=j.prepared(j.prior_features(pd.read_parquet(args.history),x)).tail(len(x))
    wins=win_cards(h,spec)
    for row in records:
        rid=row['raceID']
        row.update(wins[rid])
        if rid in old.index:
            r=old.loc[rid]
            if (row['source']!=r.inputFingerprint or row['mainWin']!=ast.literal_eval(r.combined)
                    or row['altWin']!=ast.literal_eval(r.simple) or row['full']!=r.wideEnter):
                raise ValueError('earlier trial changed')
    return records


def check_payment(raw,e):
    race=raw['prediction']
    roster={str(h['number']):h['name'] for h in race['horses']}
    signature=hashlib.sha256(json.dumps(roster,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    paid={(a,b):v for a,b,v in e['wide']}
    if (signature!=e['roster'] or e['id']!=race['raceID'] or not e['url'].endswith(e['id'])
        or not all(str(n) in roster for n in e['podium']+e['scratch'])
        or set(e['podium'])&set(e['scratch']) or len(set(e['podium']))!=3
        or len(e['wide'])!=3 or set(paid)!=set(combinations(sorted(e['podium']),2))
        or not all(type(x) is int and x>0 and x%10==0 for x in [*paid.values(),e['win']])):
        raise ValueError('receipt mismatch')
    return paid


def paper(rid,raw,rec,payment):
    check_record(rec)
    now=stamp(rec['created'])
    if (rec['source']!=raw['fingerprint'] or rec['model']!=digest(comparison_spec(True))
        or rec['id']!=rid or rec['day']!='2026-12-13' or rec['version']!='signal-pilot-1'
        or not stamp(raw['recordedAtJST'])<=now<stamp('2026-12-13T'+raw['prediction']['startTime'])):
        raise ValueError('pilot mismatch')
    check_payment(raw,payment)
    for row in rec['candidates']:
        stake=sum(row['yen'])
        if (stake not in (0,600) or bool(stake)!=rec['decisions'][row['rule']]['selected']
              or set(row['numbers'])&set(payment['scratch'])):
            raise ValueError('invalid trial')
        amount=sum(y//100*payment['win'] for x,y in zip(row['numbers'],row['yen'],strict=True)
                   if x==payment['podium'][0])
        yield dict(id=rid,rule=row['rule'],stake=stake,paid=amount,net=amount-stake,
                   source=rec['fingerprint'],url=payment['url'])


def settle(args,rows):
    public=read(args.out/'receipts.json')
    receipts={e['id']:e for e in public}
    if len(receipts)!=len(public):
        raise ValueError('duplicate receipt')
    trial=[]
    movement=[]
    for row in rows:
        rid=row['raceID']
        raw=j.validate_capture(read(args.day13/(rid+'.json')),row['day'])
        e=receipts.pop(rid,None)
        if row['source']!=raw['fingerprint']:
            raise ValueError('source changed')
        if not e:
            row['status']='waiting'
            continue
        paid=check_payment(raw,e)
        if e['scratch']:
            row['status']='excludedRunner'
            continue
        row['status']='settled'
        row['paid']=3*sum(paid.get(t,0) for t in row['tickets'])
        row['hit']=int(row['paid']>0)
        for name in ['mainWin','altWin']:
            stake=row[name]
            row[name+'Paid']=6//len(stake)*e['win'] if e['podium'][0] in stake else 0 if stake else np.nan
        if rid=='202607040410':
            trial.extend(paper(rid,raw,read(PRIOR/'pilot'/(rid+'.json')),e))
        if not raw['officialWide']:
            continue
        older=read(args.day13/('odds-'+rid+'.json'))
        age=source_age(older,stamp(raw['recordedAtJST']))
        if (older['raceID']!=rid or older['raceDate']!=row['day'] or older['apiType']!=5
          or older['frozenAtFirstSuccessfulCapture'] is not True or age<=raw['quoteAgeSeconds']):
            raise ValueError('bad quote times')
        q,r=prices(older),prices(raw['officialWide'])
        if set(q)!=set(r):
            raise ValueError('odds coverage')
        for t,v in paid.items():
            movement.append(dict(raceID=rid,a=t[0],b=t[1],olderAge=age,officialAge=raw['quoteAgeSeconds'],
                    older=q[t][0],official=r[t][0],dividend=v/100))
    if receipts or not trial:
        raise ValueError('unpaired evidence')
    j.write(trial,args.out/'pilot.csv')
    j.write(rows,args.out/'day13_settled.csv')
    j.write(metrics('day13',pd.DataFrame(rows)),args.out/'scores13.csv')
    m=pd.DataFrame(movement)
    m['linear']=m.official+(m.official-m.older)*m.officialAge/(m.olderAge-m.officialAge)
    out=[]
    for name in ['older','official','linear']:
        out.append(dict(model=name,pairs=len(m),races=m.raceID.nunique(),
            maeYen=100*(m[name]-m.dividend).abs().mean(),below=m.dividend.lt(m[name]).sum(),
            medianAge=m[name+'Age'].median() if name!='linear' else np.nan))
    j.write(m,args.out/'movement.csv')
    j.write(out,args.out/'prices.csv')


def other(out):
    w=pd.read_csv(out/'clock.csv')
    x=w[w.finish.notna()].copy()
    tests=[]
    for key in ['lastDelta','fourDelta']:
        rows=[]
        for (_,group),g in x.groupby(['id','group']):
            for a,b in combinations(g.dropna(subset=[key]).sort_values(key).to_dict('records'),2):
                if a[key]==b[key] or a['finish']==b['finish']:
                    continue
                rows.append(dict(id=a['id'],fast=int(a['finish']<b['finish']),
                    favored=int(a['pop']<b['pop']),market=int((a['finish']<b['finish'])==(a['pop']<b['pop']))))
        r=pd.DataFrame(rows)
        for sub,t in [('all',r),('fastOutsider',r[r.favored==0])]:
            tests.append(dict(signal=key,subset=sub,races=t.id.nunique(),pairs=len(t),
                fasterAhead=t.fast.sum(),marketAhead=t.market.sum(),fastPct=t.fast.mean()*100,
                marketPct=t.market.mean()*100,raceEqualFastPct=t.groupby('id').fast.mean().mean()*100))
    j.write(tests,out/'workouts.csv')
    cases=pd.read_csv(out/'incidents.csv')
    v=cases[cases.valid]
    rows=[]
    for key,t in [('flat',v),('start',v[v.start]),('other',v[~v.start]),
                  ('longshot',v[(v['pop']>=6)&(v.odds>=10)]),
                  ('anyRecorded',cases[cases.place.gt(0)&cases.odds.ge(1)])]:
        pay=t.odds*t.place.eq(1)
        rows.append(dict(group=key,n=len(t),wins=t.place.eq(1).sum(),
            expected=t.market.sum() if key!='anyRecorded' else np.nan,
            podium=t.place.le(3).sum(),roi=pay.mean()*100,
            exBest=100*(pay.sum()-pay.max())/(len(t)-1)))
    j.write(rows,out/'incidence.csv')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for k in ['cache','history','book','snapshots','day13']:
        parser.add_argument('--'+k,type=Path,required=True)
    parser.add_argument('--pilot',type=Path,nargs='+',required=True)
    parser.add_argument('--out',type=Path,default=OUT)
    args=parser.parse_args()
    args.receipts=j.ROOT/'wide_pair_support_20261212/payments.json'
    args.output=j.ROOT/'longshot_win_portfolio_20261212'
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=j.HISTORY_SHA:
        raise ValueError('history changed')
    args.out.mkdir(exist_ok=True,parents=True)
    if args.out.resolve()!=OUT.resolve():
        for name in ['receipts.json','clock.csv','incidents.csv']:
            (args.out/name).write_bytes((OUT/name).read_bytes())
    base=j.frozen_models()['coherentV2']
    alt=reduced(args.cache)
    (args.out/'model.json').write_text(json.dumps(alt,indent=2)+'\n')
    rows=today(args,base,alt)
    j.write(rows,args.out/'day13.csv')
    settle(args,rows)
    other(args.out)
    j.write(earlier(args,base,alt),args.out/'historical.csv')
