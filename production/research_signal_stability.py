"""Replay common-entry sensitivity using only preceding dates for price moves."""
import argparse
from pathlib import Path
import hashlib
import pandas as pd
import numpy as np
from research_wide_agreement import (j, read, win_cards, OUT, PRIOR, live_inputs, comparison_spec)
from research_longshot_forward import fit_price,closing


def stress(field,past):
    if past.day.max()>=field.day.min() or past.id.nunique()!=1 or not past.final.gt(0).all():
        raise ValueError('only complete past races')
    order=['popularity','odds','number']
    t=field.sort_values(order).copy()
    g=past.sort_values(order)
    z=np.interp(np.linspace(0,1,len(t)),np.linspace(0,1,len(g)),np.log(g.final/g.odds))
    inv=1/(t.odds.to_numpy()*np.exp(z))
    target=(1/t.odds).sum()
    if not 0<target<len(inv):
        raise ValueError('invalid overround')
    inv*=target/inv.sum()
    while (inv>1).any():
        free=inv<1
        inv[~free]=1
        inv[free]*=(target-(~free).sum())/inv[free].sum()
    return 1/pd.Series(inv,index=t.index).reindex(field.index)


def common(t,spec):
    card=win_cards(t,spec)[t.id.iloc[0]]
    return tuple(sorted(card['mainWin'])) if card['winBoth'] else ()


def rerank(t,odds):
    f=t.assign(odds=odds).sort_values(['odds','number'])
    return f.assign(popularity=np.arange(1,len(f)+1))


def replay(h,args):
    outcomes={r['raceID']:r for p in [args.results,*[args.previous/(d+'.json') for d in
             ['20261130','20261205','20261206','20261212']]] for r in read(p)}
    receipts={r['raceID']:(r['winner'],r['yen']) for r in read(args.output/'win_payments.json')}
    receipts.update({r['id']:(r['podium'][0],r['win']) for r in read(OUT/'receipts.json')})
    spec=comparison_spec(True)
    frames=[]
    for rid,f in h.groupby('id'):
        rec=outcomes[rid]
        found=pd.DataFrame(rec['horses']).set_index('number',verify_integrity=True)
        if (set(found.index)!=set(f.number) or rec['raceDate']!=str(f.day.iloc[0].date())
             or any(not k.startswith(found.at[n,'name']+'_') for k,n in zip(f.馬キー,f.number))):
            raise ValueError('identity mismatch')
        frames.append(f.assign(final=f.number.map(found.finalOdds).astype(float),
                          rankFinal=f.number.map(found.popularity).astype(float)))
    panel=pd.concat(frames,ignore_index=True)
    panel['complete']=panel.final.gt(0).groupby(panel.id).transform('all')
    rows=[]
    for day,g in panel.groupby('day'):
        prev=panel[panel.day.lt(day)&panel.complete]
        if prev.empty:
            continue
        price=fit_price(prev)
        for rid,r in g.groupby('id'):
            t=r.drop(columns=['final','rankFinal','complete'])
            picks=common(t,spec)
            estimate=common(rerank(t,closing(t,price)),spec)
            keep=None
            amount=0
            if picks:
                keep=np.mean([common(rerank(t,stress(t,b)),spec)==picks for _,b in prev.groupby('id')])
                winner,=[a['number'] for a in outcomes[rid]['horses'] if a['finishPosition']==1]
                if winner in picks:
                    number,yen=receipts[rid]
                    if number!=winner or yen<=0:
                        raise ValueError('wrong dividend')
                    amount=yen*6//len(picks)
            actual=None
            if r.complete.all():
                if not r.rankFinal.gt(0).all():
                    raise ValueError('bad final popularity')
                actual=common(t.assign(odds=r.final,popularity=r.rankFinal),spec)
            rows.append(dict(id=rid,day=day,prior=price['races'],picks=picks,estimated=estimate,
                final=actual,available=actual is not None,entered=bool(picks),kept=keep,
                retained=bool(picks and keep>.5),oneEstimate=bool(picks and picks==estimate),paid=amount))
    x=pd.DataFrame(rows)
    if len(x)!=101 or x.available.sum()!=78:
        raise ValueError('different universe')
    j.write(x,args.out/'stress.csv')
    j.write([j.scores('all',name,x.day,x.paid.where(x[name]))
            for name in ['entered','oneEstimate','retained']],args.out/'filter.csv')


def inputs(args):
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=j.HISTORY_SHA:
        raise ValueError('history mismatch')
    args.receipts=j.ROOT/'wide_pair_support_20261212/payments.json'
    args.output=j.ROOT/'longshot_win_portfolio_20261212'
    prior=j.frozen_inputs(args)[2]
    archive=pd.read_csv(OUT/'day13_settled.csv',dtype={'raceID':str})
    later=[live_inputs(j.validate_capture(read(args.day13/(r.raceID+'.json')),r.day)['prediction'])
           for r in archive.itertuples() if r.status=='settled']
    entries=pd.concat([prior,*later],ignore_index=True)
    return j.prepared(j.prior_features(pd.read_parquet(args.history),entries)).tail(len(entries)).copy()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('history','results','book','day13','previous'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--pilot',type=Path,nargs='+',required=True)
    p.add_argument('--out',type=Path,default=OUT)
    args=p.parse_args()
    replay(inputs(args),args)
