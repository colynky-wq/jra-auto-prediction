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


def prior_day_rate(day,group,delta,weight=100):
    a=pd.DataFrame(dict(day=day,key=group,x=delta))
    d=a.groupby(['key','day']).x.agg(['sum','count']).sort_index()
    before=d.groupby(level=0).cumsum()-d
    rate=before['sum']/(weight+before['count'])
    return rate.reindex(pd.MultiIndex.from_frame(a[['key','day']])).to_numpy()


def earlier_bias(v):
    # Retrospective proxy only. Use strictly earlier race numbers at this venue and surface.
    x=v[['day','id','front','market','win','surface']].copy()
    x['shift']=x.front*(x.win-x.market)
    u=x.groupby('id').agg(day=('day','first'),surface=('surface','first'),delta=('shift','sum'))
    u['venue']=u.index.str[4:6]
    g=u.groupby(['day','venue','surface'])
    b=(g.delta.cumsum()-u.delta)/(3+g.cumcount())
    return x.id.map(b)*x.front


def make_inputs(h):
    t=h[h.日付<=j.END].copy()
    if t.duplicated(['馬キー','日付']).any() or not t.日付.is_monotonic_increasing:
        raise ValueError('history must be chronological')
    key=t.レースID
    good=t.着順.gt(0)&~t.障害.astype(bool)
    def lag(x):
        return x.where(good).groupby(t.馬キー,sort=False).shift()
    clock=t.タイム秒.where(good&t.タイム秒.gt(30))
    t['margin']=lag(((clock-clock.groupby(key).transform('min'))*1000/t.距離).clip(0,4))
    t['closingRank']=lag(t.上がり3F.where(t.上がり3F.between(25,60)).groupby(key).rank(pct=True))
    t['lateGain']=lag(t.初角.where(t.初角.gt(0))/t.頭数-t.finish)
    t['closeLoss']=lag((t.着順.ge(5)&((clock-clock.groupby(key).transform('min'))<=.5)).astype(float))
    t['opponents']=lag((t.rating.groupby(key).transform('mean')-t.rating)*t.頭数/(t.頭数-1).clip(lower=1))
    t['rest']=np.log1p(t.groupby('馬キー').日付.diff().dt.days.clip(0,365))
    body=t.馬体重.where(t.馬体重.between(300,650))
    t['body']=body
    t['move']=t.増減.where(t.増減.abs()<=40)/body
    t['absMove']=t.move.abs()
    t['load']=t.斤量.where(t.斤量.between(40,70))
    t['loadChange']=t.load-lag(t.load)
    t['riderChange']=(t.騎手!=lag(t.騎手)).astype(float)
    t['age']=t.年齢
    v,_=j.race_features(t,start=2015)
    v=v.rename(columns={'日付':'day','芝ダ':'surface','馬番':'number','単勝オッズ':'odds'})
    v['rider']=prior_day_rate(v.day,v.騎手,v.win-v.market)
    v['riderHorse']=prior_day_rate(v.day,v.騎手.fillna('?')+'_'+v.馬キー,v.win-v.market,5)
    v['trainer']=prior_day_rate(v.day,v.調教師,v.win-v.market)
    v['bias']=earlier_bias(v)
    v['fav']=v.人気.eq(1)
    v['leader']=v.人気.le(3).astype(float)
    v['logp']=np.log(v.market)
    v['squared']=v.logp**2
    v['crowd']=v.front*(v.groupby('id').front.transform('sum')-v.front)
    v['favBad']=v.bad*v.leader
    v['favClose']=v.margin*v.leader
    v['gap']=v.rating-v.groupby('id').rating.transform('mean')
    for c in ['vol','coursePenalty','distPenalty','bad','crowd','gap','opponents','margin']:
        v['dogX'+c]=v.dog*v[c].where(v.leader.eq(1)).groupby(v.id).transform('mean')
    v['count']=v.groupby('id').dog.transform('sum')
    v['field']=v.groupby('id').id.transform('size')
    v['density']=v.logp*v['field']
    v['tight']=v.logp*v.groupby('id').market.transform('max')
    v['year']=v.day.dt.year
    return v[v['count'].ge(3)&v.groupby('id').fav.transform('sum').eq(1)].reset_index(drop=True)


BASE=['logp','squared','leader','dog','density','tight']
FORM=['gap','form','n','vol','bad','distCount','distPenalty','courseCount','coursePenalty','front','crowd']
LAST=['margin','closingRank','lateGain','closeLoss','opponents','rest']
RIDER=['rider','riderHorse','trainer','riderChange']
WEIGHT=['age','load','loadChange','body','move','absMove']
CROSS=['favBad','favClose']+['dogX'+c for c in
              ['vol','coursePenalty','distPenalty','bad','crowd','gap','opponents','margin']]
SPECS={'marketFit':BASE,'form':BASE+FORM,'previous':BASE+FORM+LAST,
       'people':BASE+FORM+RIDER,'weight':BASE+FORM+WEIGHT,'day':BASE+FORM+['bias'],
       'interaction':BASE+FORM+LAST+CROSS,'all':BASE+FORM+LAST+RIDER+WEIGHT+CROSS+['bias']}


def soft(s,ix):
    peak=np.full(ix.max()+1,-np.inf)
    np.maximum.at(peak,ix,s)
    p=np.exp(s-peak[ix])
    return p/np.bincount(ix,weights=p)[ix]


def fold(v,year):
    past=v.year.lt(year).to_numpy()
    test=v.year.eq(year).to_numpy()
    if not past.any() or not test.any() or v.day[past].max()>=v.day[test].min():
        raise ValueError('invalid time split')
    frame=v.loc[test,['id','day','year','number','market','dog','fav','win','odds']].copy()
    cols=SPECS['all']
    raw=v[cols].to_numpy(float)
    center=np.nanmedian(raw[past],axis=0)
    x=np.where(np.isfinite(raw),raw,center)-center
    x=(x/np.maximum(x[past].std(0),1e-6)).clip(-5,5)
    ix=pd.factorize(v.id[past])[0]
    target=v.win.to_numpy()[past]
    offset=v.logp.to_numpy()
    future=pd.factorize(frame.id)[0]
    for name,keys in SPECS.items():
        z=x[:,[cols.index(k) for k in keys]]
        a=z[past].copy(order='C')
        o=offset[past]
        def objective(w):
            p=soft(o+a@w,ix)
            return -target@np.log(p)+10*(w@w),a.T@(p-target)+20*w
        fit=minimize(objective,np.zeros(a.shape[1]),jac=True,method='L-BFGS-B',options={'ftol':1e-10})
        if not fit.success:
            raise ValueError(fit.message)
        frame[name]=soft(offset[test]+z[test]@fit.x,future)
    return frame


def binary(y,p):
    if np.any((p<=0)|(p>=1)):
        raise ValueError('bad probabilities')
    return -y*np.log(p)-(1-y)*np.log1p(-p)


def tests(t,f,out):
    if set(t.id)!=set(f.id) or t.id.nunique()!=14528:
        raise ValueError('race frame mismatch')
    t=t.reset_index(drop=True)
    names=['market',*SPECS]
    if not np.allclose(t.groupby('id')[names].sum(),1):
        raise ValueError('not normalized')
    a=t[t.fav].set_index('id').sort_index()
    d=t[t.dog].copy()
    d['yen']=(d.odds*100*d.win).round()
    b=d.groupby('id')[['win',*names]].sum().loc[a.index]
    metrics=[]
    annual=[]
    for model in names:
        card=j.ranked(d,model,'odds')
        val=j.allocation(card)['select']
        for label,m in [('total',a.year.gt(0)),*[(str(y),a.year.eq(y)) for y in range(2022,2027)]]:
            annual.append(j.scores(label,model,card.day[m],val[m]))
        for event,g in [('fav',a),('dog',b)]:
            loss=binary(g.win,g[model])
            for ref in ['marketFit','form']:
                diff=(loss-binary(g.win,g[ref])).to_numpy()
                lo,hi=sample_ci(a.day,diff[:,None])[:,0]
                metrics.append(dict(event=event,model=model,base=ref,loss=loss.mean(),change=diff.mean(),
                        low=lo,high=hi,expected=g[model].sum(),actual=g.win.sum(),topHits=(card.firstPaid>0).sum()))
    j.write(annual,out/'models.csv')
    j.write(metrics,out/'errors.csv')
    weak=a['all']<a.marketFit
    strong=b['all']>b.marketFit
    combined=j.ranked(f,'combined','odds')
    simple=j.ranked(f,'simple','odds')
    x=j.allocation(combined)['select']
    y=j.allocation(simple)['select']
    groups={'all':a.year.gt(0),'weakFav':weak,'dogUp':strong,'both':weak&strong,
            'rest':~(weak&strong),'consensus':x.notna()&y.notna(),
            'consensusBoth':x.notna()&y.notna()&weak&strong}
    blocks=[]
    for label,flag in groups.items():
        for tag,mask in [('total',flag),*[(str(i),flag&a.year.eq(i)) for i in range(2022,2027)]]:
            if not mask.any():
                continue
            h=b[mask]
            excess=100*(h.win-h.marketFit)
            lo,hi=sample_ci(a.day[mask],excess.to_numpy()[:,None])[:,0]
            item=dict(group=label,period=tag,n=len(h),favExpected=a.marketFit[mask].sum(),
                favWins=a.win[mask].sum(),dogExpected=h.marketFit.sum(),dogModel=h['all'].sum(),dogWins=h.win.sum(),
                diffPP=excess.mean(),lo=lo,hi=hi)
            for name,pay in [('full',x),('simple',y)]:
                sub=pay[mask].dropna()
                item.update({name+'Entered':len(sub),name+'Hits':sub.gt(0).sum(),name+'ROI':sub.mean()/6})
            blocks.append(item)
    j.write(blocks,out/'gates.csv')


def overlap(f,out):
    a,b=[j.ranked(f,name,'odds') for name in ('combined','simple')]
    x,y=[j.allocation(v)['select'] for v in [a,b]]
    both=x.notna()&y.notna()
    def keys(v):
        return [tuple(sorted(n for n,e in [(r.first,r.ev1),(r.second,r.ev2)] if e>=1)) for r in v.itertuples()]
    same=pd.Series([u==v for u,v in zip(keys(a),keys(b))],index=a.index)
    summary=[]
    for name,mask in [('identical',both&same),('different',both&~same),
                      ('bothWithout2025',both&a.day.dt.year.ne(2025)),
                      ('bothMargin5',both&(a[['ev1','ev2']].max(axis=1)>=1.05)&(b[['ev1','ev2']].max(axis=1)>=1.05))]:
        if mask.any():
            for k,v in [('combined',x),('simple',y)]:
                summary.append(j.audit_table(a[mask],v[mask],name+'_'+k))
    for k,v,pay in [('combined',a,x),('simple',b,y)]:
        # Retrospective volume control only. Uses the year's realized number of agreements.
        ev=v[['ev1','ev2']].max(axis=1)
        pick=pd.Series(False,index=a.index)
        for year,block in a.groupby(a.day.dt.year):
            count=int(both.loc[block.index].sum())
            pick.loc[ev.loc[block.index].nlargest(count).index]=True
        summary.append(j.audit_table(a,pay.where(both),'consensus_'+k,pay.where(pick)))
        summary.append(j.audit_table(a[pick],pay[pick],'equalVolume_'+k))
    j.write(summary,out/'robust.csv')
    j.write(pd.DataFrame(dict(id=a.index,day=a.day,same=same,combined=x,simple=y,
        fullPicks=keys(a),simplePicks=keys(b)))[both],out/'shared.csv')


def drift(h,spec,results,out):
    base=read(j.REPORT/'joint_model.json')
    recent=j.prepared(h)
    recent=recent[recent.day>j.END]
    rows=[]
    for day,block in recent.groupby('day'):
        path=results/(day.strftime('%Y%m%d')+'.json')
        if not path.exists():
            path=results/'reports'/day.strftime('%Y%m%d')/'ResultData.json'
        known={r['raceID']:r for r in read(path)}
        for rid,t in block.groupby('id'):
            rec=known[rid]
            found=pd.DataFrame(rec['horses']).set_index('number',verify_integrity=True)
            if (rec['raceDate']!=str(day.date()) or set(t.number)!=set(found.index) or
                any(not key.startswith(found.at[n,'name']+'_') for key,n in zip(t.馬キー,t.number))):
                raise ValueError('field mismatch')
            if not found.finalOdds.astype(float).gt(0).all():
                continue
            updated=t.assign(odds=t.number.map(found.finalOdds),popularity=t.number.map(found.popularity))
            if not updated.popularity.ge(1).all():
                raise ValueError('missing final rank')
            plans=[]
            for q in [t,updated]:
                dogs=j.predict_frozen(q,base)
                if len(dogs):
                    dogs['simple']=j.infer(dogs.assign(pace=dogs.market),spec)
                plans.append([selected(dogs,k) for k in ('combined','simple')])
            for k,(before,after) in enumerate(zip(*plans)):
                rows.append(dict(day=day,id=rid,model=['combined','simple'][k],before=before,after=after,
                                 overlap=len(set(before)&set(after))))
    if len(rows)!=112:
        raise ValueError('unexpected closing odds coverage')
    j.write(rows,out/'drift.csv')


def settle_public(folder,out):
    import ast
    import itertools
    data=read(out/'payouts.json')
    receipts={r['id']:r for r in data}
    if len(receipts)!=len(data):
        raise ValueError('duplicate public result')
    ledger=[]
    for r in pd.read_csv(out/'dec13.csv',dtype={'id':str}).itertuples():
        strategies={'combined':ast.literal_eval(r.combined),'simple':ast.literal_eval(r.simple),
                    'wide':ast.literal_eval(r.wide) if r.wideEnter else []}
        strategies['common']=strategies['combined'] if strategies['simple'] else []
        if not any(strategies.values()):
            continue
        rid=r.id
        p=receipts.pop(rid,None)
        if p:
            raw=j.validate_capture(read(folder/(rid+'.json')),'2026-12-13')
            names={str(h['number']):h['name'] for h in raw['prediction']['horses']}
            roster=hashlib.sha256(json.dumps(names,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            wide={(a,b):v for a,b,v in p['wide']}
            if (r.inputFingerprint!=raw['fingerprint'] or p['roster']!=roster or len(wide)!=3
                or len(p['wide'])!=3 or len(set(p['podium']))!=3 or not all(str(n) in names for n in p['podium'])
                or set(wide)!=set(itertools.combinations(sorted(p['podium']),2))
                or not all(type(n) is int and n>0 and n%10==0 for n in [p['win'],*wide.values()])):
                raise ValueError('payment mismatch')
        for mode,nums in strategies.items():
            if not nums:
                continue
            paid=None
            if p:
                if mode=='wide':
                    paid=sum(wide.get(tuple(t),0) for t in nums)*3
                else:
                    paid=(6//len(nums))*p['win'] if p['podium'][0] in nums else 0
            ledger.append(dict(id=rid,mode=mode,selected=nums,stake=600,settled=bool(p),paid=paid))
    if receipts:
        raise ValueError('unexpected receipt')
    j.write(ledger,out/'settled.csv')


def main():
    import argparse
    parser=argparse.ArgumentParser()
    for key in ['history','book','results','folder']:
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--pilot',type=Path,nargs='+',required=True)
    parser.add_argument('--out',type=Path,default=OUT)
    args=parser.parse_args()
    args.output=j.ROOT/'longshot_win_portfolio_20261212'
    args.receipts=j.ROOT/'wide_pair_support_20261212/payments.json'
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=j.HISTORY_SHA:
        raise ValueError('history mismatch')
    out=args.out
    out.mkdir(parents=True,exist_ok=True)
    if out.resolve()!=OUT.resolve():
        (out/'payouts.json').write_bytes((OUT/'payouts.json').read_bytes())
    history=pd.read_parquet(args.history)
    paid,races,entries=j.frozen_inputs(args)
    h=j.prior_features(history,entries)
    spec,f=paired(j.predictions(h,paid,races),out)
    current(history,args.folder,spec,out)
    overlap(f,out)
    drift(h,spec,args.results,out)
    settle_public(args.folder,out)
    v=make_inputs(h)
    tests(pd.concat([fold(v,i) for i in range(2022,2027)]),f,out)


if __name__=='__main__':
    main()
