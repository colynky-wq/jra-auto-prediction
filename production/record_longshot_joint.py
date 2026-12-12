"""Optional research-only, first-write forecasts and separate settlement."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import pandas as pd

from research_longshot_forward import (JST, load, stamp, read, digest, live_inputs, check_time,
    write_first, check_record, reconcile, HISTORY_SHA, prior_features, closing)
from research_longshot_joint import REPORT, prepared, predict_frozen, reprice

MODEL = REPORT/'joint_model.json'


def choose(d,prob,price,name):
    two = d.sort_values([prob,'odds','number'],ascending=[False,True,True]).head(2)
    keep = two[two[prob]*two[price]>=1]
    n = len(keep)
    return dict(rule=name,numbers=keep.number.astype(int).tolist(),yen=[600//n]*n if n else [],
                top=two.number.astype(int).tolist(),probabilities=two[prob].tolist(),
                odds=two[price].tolist(),eligible=bool(n))


def plans(field,model):
    field=field.copy()
    field['estimate']=closing(field,model['price'])
    d=predict_frozen(field,model)
    if d.empty:
        return []
    d['joint']=reprice(d,'combined')
    return [choose(d,'combined','odds','quoted'),choose(d,'combined','estimate','priceOnly'),
            choose(d,'joint','estimate','joint')]


def record(args):
    spec=read(MODEL)
    raw=load(args.root,args.day,args.race)
    race=raw['prediction']
    h=live_inputs(race)
    deadline=check_time(race,datetime.now(JST),spec)
    if spec['history']!=HISTORY_SHA or hashlib.sha256(args.history.read_bytes()).hexdigest()!=HISTORY_SHA:
        raise ValueError('history changed')
    field=prepared(prior_features(pd.read_parquet(args.history),h)).tail(len(h)).copy()
    choices=plans(field,spec)
    now=datetime.now(JST)
    check_time(race,now,spec)
    if stamp(raw['recordedAtJST'])>now:
        raise ValueError('future capture')
    data=dict(researchOnly=True,version='joint-20261213',day=args.day,id=args.race,created=now.isoformat(),
              deadline=deadline.isoformat(),model=digest(spec),source=raw['fingerprint'],
              roster={str(x['number']):x['name'] for x in race['horses']},candidates=choices,
              decisions={x['rule']:{'selected':x['eligible']} for x in choices})
    data['fingerprint']=digest(data)
    path=args.folder/'joint-20261213'/args.day/(args.race+'.json')
    if not write_first(path,data,deadline,lambda:datetime.now(JST)):
        raise ValueError('late forecast')
    return path


def settle(args):
    spec=read(MODEL)
    data=read(args.record)
    check_record(data)
    raw=load(args.root,data['day'],data['id'])
    race=raw['prediction']
    live_inputs(race)
    if (data['version']!='joint-20261213' or data['model']!=digest(spec) or raw['fingerprint']!=data['source']
            or stamp(raw['recordedAtJST'])>stamp(data['created'])
            or check_time(race,stamp(data['created']),spec)!=stamp(data['deadline'])):
        raise ValueError('source changed')
    result,=[x for x in read(args.results) if x['raceID']==data['id']]
    receipt,=[x for x in read(args.payments) if x['raceID']==data['id']]
    out=reconcile(data,result,receipt)
    with args.record.with_suffix('.settled.json').open('x') as stream:
        json.dump(out,stream,indent=2)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='mode',required=True)
    for mode,paths in [('record',['root','history','folder']),('settle',['root','record','results','payments'])]:
        cmd=sub.add_parser(mode)
        for key in paths:
            cmd.add_argument('--'+key,type=Path,required=True)
        if mode=='record':
            cmd.add_argument('--day',required=True)
            cmd.add_argument('--race',required=True)
    args=parser.parse_args()
    if args.mode=='record':
        print(record(args))
    else:
        settle(args)
