"""Ex-post price stability check. No result is used to construct the original decisions."""
import ast
import argparse
import hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from research_wide_agreement import OUT, j, read, live_inputs, comparison_spec, win_cards
from research_longshot_forward import closing


def compare(args):
    spec=comparison_spec(True)
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=j.HISTORY_SHA:
        raise ValueError('history mismatch')
    official={r['raceID']:r for r in read(args.results)}
    archive=pd.read_csv(OUT/'day13_settled.csv',dtype={'raceID':str}).set_index('raceID')
    evidence={e['id']:e for e in read(OUT/'receipts.json')}
    fields=[]
    finals={}
    for rid,rec in archive.iterrows():
        if rec.status!='settled':
            continue
        raw=j.validate_capture(read(args.folder/(rid+'.json')),rec.day)
        race=raw['prediction']
        result=official[rid]
        podium=[h['number'] for h in sorted(result['horses'],key=lambda h:h.get('finishPosition') or 999)
                if h.get('finishPosition') in (1,2,3)]
        match=lambda x:{h['number']:h['name'] for h in x['horses']}
        if (match(result)!=match(race) or result['raceDate']!=rec.day or raw['fingerprint']!=rec.source
                or evidence[rid]['podium']!=podium):
            raise ValueError('race or result mismatch '+rid)
        fields.append(live_inputs(race))
        finals[rid]=pd.DataFrame(result['horses']).set_index('number',verify_integrity=True)
    entries=pd.concat(fields,ignore_index=True)
    h=j.prepared(j.prior_features(pd.read_parquet(args.history),entries)).tail(len(entries)).copy()
    h['estimate']=closing(h,spec['price'])
    records=[]
    for rid,t in h.groupby('id'):
        final=finals[rid]
        f=t.assign(odds=t.number.map(final.finalOdds),popularity=t.number.map(final.popularity))
        if not f.odds.ge(1).all() or not f.popularity.gt(0).all():
            raise ValueError('closing quote missing')
        a,b=[win_cards(x,spec)[rid] for x in [t,f]]
        if any(a[name]!=ast.literal_eval(archive.at[rid,name]) for name in ('mainWin','altWin')):
            raise ValueError('replay drift')
        mask=t.popularity.ge(6)&t.odds.ge(10)&t.odds.lt(15)
        row=dict(id=rid,pre=a['winBoth'],post=b['winBoth'],first=a['mainWin'],final=b['mainWin'],
                 runners=len(t),bandN=mask.sum())
        for c in ('odds','estimate'):
            delta=np.abs(np.log(t[c]/f.odds))
            row[c]=delta.mean()
            row[c+'Band']=delta[mask].mean()
        records.append(row)
    j.write(records,args.out/'closing.csv')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for k in ('results','folder','history'):
        p.add_argument('--'+k,type=Path,required=True)
    p.add_argument('--out',default=OUT,type=Path)
    compare(p.parse_args())
