"""One-shot paper trial from a signed-by-digest Wide pilot input. No purchase or live update."""
import argparse
from datetime import datetime
import hashlib
from pathlib import Path
import pandas as pd

from jra_wide_pilot import validate_capture
from research_longshot_forward import (JST, read, stamp, digest, live_inputs, check_time,
    check_record, write_first, HISTORY_SHA, prior_features, reconcile)
from record_longshot_joint import plans, comparison_spec, prepared


def source(args):
    raw=validate_capture(read(args.capture),args.day)
    race=raw['prediction']
    if race['raceID']!=args.race or not args.race.isdigit() or len(args.race)!=12:
        raise ValueError('wrong race')
    return raw,race,live_inputs(race),comparison_spec(True)


def record(args):
    raw,race,entries,spec=source(args)
    now=datetime.now(JST)
    deadline=check_time(race,now,spec)
    if stamp(raw['recordedAtJST'])>now or not args.day.startswith('2026-12-'):
        raise ValueError('bad source date')
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=HISTORY_SHA or spec['history']!=HISTORY_SHA:
        raise ValueError('history mismatch')
    h=prepared(prior_features(pd.read_parquet(args.history),entries)).tail(len(entries)).copy()
    rows=plans(h,spec)
    now=datetime.now(JST)
    check_time(race,now,spec)
    data=dict(version='signal-pilot-1',researchOnly=True,source=raw['fingerprint'],model=digest(spec),
              day=args.day,id=args.race,created=now.isoformat(),deadline=deadline.isoformat(),
              roster={str(x['number']):x['name'] for x in race['horses']},candidates=rows,
              decisions={x['rule']:{'selected':x['eligible']} for x in rows})
    data['fingerprint']=digest(data)
    if not write_first(args.folder/(args.race+'.json'),data,deadline,lambda:datetime.now(JST)):
        raise ValueError('forecast deadline passed')


def settle(args):
    raw,race,_,spec=source(args)
    path=args.folder/(args.race+'.json')
    data=read(path)
    check_record(data)
    created=stamp(data['created'])
    if (data['version']!='signal-pilot-1' or data['source']!=raw['fingerprint']
        or data['model']!=digest(spec) or data['id']!=args.race or data['day']!=args.day
        or created<stamp(raw['recordedAtJST']) or check_time(race,created,spec)!=stamp(data['deadline'])):
        raise ValueError('forecast or source mismatch')
    result,=[r for r in read(args.results) if r['raceID']==args.race]
    receipt,=[r for r in read(args.payments) if r['raceID']==args.race]
    import json
    out=reconcile(data,result,receipt)
    with path.with_suffix('.settled.json').open('x') as stream:
        json.dump(out,stream,indent=2)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(required=True,dest='mode')
    for mode,files in [('record',['history']),('settle',['payments','results'])]:
        cmd=sub.add_parser(mode)
        for name in ['capture','folder',*files]:
            cmd.add_argument('--'+name,type=Path,required=True)
        for name in ('race','day'):
            cmd.add_argument('--'+name,required=True)
    args=p.parse_args()
    (record if args.mode=='record' else settle)(args)
