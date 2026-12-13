"""Frozen comparisons on archived inputs. Never submit or modify a live ticket."""
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize
import research_longshot_joint as j
from research_longshot_forward import live_inputs, read
from research_longshot_second import sample_ci
from research_wide_pair_support import forecast
from research_wide_race_context import aligned_candidates
from record_longshot_joint import choose

OUT=j.ROOT/'longshot_signal_20261213'


def selected(t,prob):
    if t.empty:
        return []
    return choose(t,prob,'odds','selected')['numbers']


def current(history,folder,spec,out):
    base=read(j.REPORT/'joint_model.json')
    wide=j.frozen_models()['coherentV2']
    rows={}
    entries=[]
    for p in sorted(folder.glob('2026*.json')):
        raw=j.validate_capture(read(p),'2026-12-13')
        race=raw['prediction']
        rid=race['raceID']
        saved=read(folder/('top-'+rid+'.json'))
        if (rid!=p.stem or rid in rows or raw['longshotFingerprint']!=saved['recordFingerprint']
                or not aligned_candidates(race,saved)):
            raise ValueError('source mismatch')
        pairs,ratios,chance=forecast(race,saved,wide)
        sealed=raw['probabilityCards']['coherentV2/pairRank']['tickets'][:2]
        if pairs!=[(x['a'],x['b']) for x in sealed]:
            raise ValueError('wide replay mismatch')
        gate=chance>=j.CUTS['chance'] and ratios.mean()>=j.CUTS['relative']
        entries.append(live_inputs(race))
        rows[rid]=dict(id=rid,inputFingerprint=raw['fingerprint'],sourceTime=raw['recordedAtJST'],
                       start=race['startTime'],wide=pairs,wideEnter=bool(gate))
    if len(entries)!=26:
        raise ValueError('wrong snapshot boundary')
    now=pd.concat(entries,ignore_index=True)
    fields=j.prepared(j.prior_features(history,now)).tail(len(now))
    for rid,f in fields.groupby('id'):
        t=j.predict_frozen(f,base)
        if len(t):
            t['simple']=j.infer(t.assign(pace=t.market),spec)
        rows[rid].update(eligible=bool(len(t)),combined=selected(t,'combined'),simple=selected(t,'simple'))
    j.write(list(rows.values()),out/'dec13.csv')


def paired(panel,out):
    hist=panel[panel.day<=j.END].copy()
    spec=j.fit_joint(hist[hist.year<2026].assign(pace=lambda a:a.market),True)
    (out/'simple.json').write_text(json.dumps(spec,indent=2)+'\n')
    full=j.joint_scores(panel)
    simple=j.joint_scores(panel.assign(pace=panel.market))
    if not full.id.equals(simple.id) or not full.number.equals(simple.number):
        raise ValueError('unpaired sample')
    full['simple']=simple.combined
    f=full[full.day<=j.END].copy()
    a,b=[j.ranked(f,name,'odds') for name in ['combined','simple']]
    x,y=[j.allocation(v)['select'] for v in (a,b)]
    if (len(a),x.count(),y.count(),(x>0).sum(),(y>0).sum())!=(14528,955,707,82,71):
        raise ValueError('historical check failed')
    z=pd.DataFrame(dict(day=a.day,combined=x,simple=y))
    rows=[]
    for label,active in [('total',a.day.notna()),('both',x.notna()&y.notna()),
                          ('combinedOnly',x.notna()&y.isna()),('simpleOnly',x.isna()&y.notna()),
                          ('single',(b.ev1>=1)^(b.ev2>=1)),('dual',(b.ev1>=1)&(b.ev2>=1)),
                          ('agreeFirst',a['first']==b['first']),('differFirst',a['first']!=b['first']),
                          *[(str(i),a.day.dt.year==i) for i in range(2022,2027)]]:
        for name,pay in [('combined',x),('simple',y)]:
            if not pay[active].notna().any():
                continue
            rows.append(j.audit_table(a[active],pay[active],label+'_'+name,
                        x[active] if name=='simple' and label=='total' else None))
    dual=(b.ev1>=1)&(b.ev2>=1)
    if dual.any():
        rows.append(j.audit_table(b[dual],6*b.firstPaid[dual],'dual_firstOnly'))
    for name in ('combined','simple'):
        late=full[full.day>j.END]
        t=j.ranked(late,name,'odds')
        rows.append(j.audit_table(t,j.allocation(t)['select'],'saved_'+name))
    j.write(rows,out/'paired.csv')
    j.write(z.assign(enteredBoth=x.notna()&y.notna()).groupby('day').agg(
        combined=('combined','count'),simple=('simple','count'),shared=('enteredBoth','sum'),
        combinedReturn=('combined','sum'),simpleReturn=('simple','sum')).reset_index(),out/'daily.csv')
    return spec,f
