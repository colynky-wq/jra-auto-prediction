"""Retrospective comparisons. Stakes are hypothetical. No live actions."""
import argparse
import ast
import json
import hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize

from research_longshot_forward import ROOT, HISTORY_SHA, prior_features, read, frozen_inputs, closing, fit_price
from research_longshot_pace import END, predictions, PACE, features as pace_features
from research_longshot_forward import ordered, rank_dogs, race_features
from research_longshot_scenarios import (build_races, outcome_probabilities, pair_marginals,
    forecast, frozen_models, replay, validate_capture, CAPTURE_NAME)
from research_longshot_wide_odds_replay import prices

REPORT = ROOT/'longshot_joint_20261213'
PREV = ROOT/'longshot_forward_20261213'
CUTS = read(ROOT/'wide_skip_20261212/thresholds.json')['2']


def write(rows, path):
    pd.DataFrame(rows).to_csv(path,index=False,float_format='%.9g')


def scores(group, rule, day, paid, reference=None):
    """A missing value represents a skip, not a zero payout."""
    x = pd.Series(np.asarray(paid,float))
    t = x.dropna()
    if not len(t):
        return dict(group=group,rule=rule,total=len(x),entered=0,hits=0,profit=0,net=0)
    s = dict(group=group,rule=rule,total=len(x),entered=len(t),hits=int((t>0).sum()),
             profit=int((t>600).sum()),hitPct=100*(t>0).mean(),profitPct=100*(t>600).mean(),
             roi=t.mean()/6,net=int(t.sum()-600*len(t)),withoutBest=int(t.sum()-t.max()-600*(len(t)-1)))
    if reference is not None:
        b = pd.Series(np.asarray(reference,float))
        if not b.isna().equals(x.isna()):
            raise ValueError('unpaired comparison')
        daily = pd.DataFrame(dict(day=np.array(day),d=(x-b)/6,n=x.notna().astype(int))).groupby('day').sum()
        daily = daily[daily.n>0]
        if len(daily)>1:
            z = np.random.default_rng(20261213).integers(len(daily),size=(3000,len(daily)))
            diff = daily.d.to_numpy()[z].sum(1)/daily.n.to_numpy()[z].sum(1)
            s['deltaLo'],s['deltaHi'] = np.quantile(diff,[.025,.975])
            s['delta'] = (x-b).mean()/6
    return s


def add_third(chance2, chance3, relative2, relative3rd):
    return chance3-chance2 >= chance2/4 and relative3rd >= relative2


def price_decision(q, low, mask, p):
    if not np.isfinite(low).all() or min(low)<1:
        raise ValueError('bad quotes')
    ev = q*low
    k = 3 if ev[2]>=max(1,ev[:2].mean()) else 2
    # Prices are multiples of 0.1. Work in integer tenths for strict profit.
    totals = mask[:,:k] @ np.rint(10*low[:k]).astype(int)
    return dict(ev2=ev[:2].mean(),evThird=ev[2],priceCount=k,
                priceEntry=ev[:k].mean()>=1,projectedHit=p[totals>0].sum(),
                projectedProfit=p[totals>10*k].sum())


def wide_pick(field,numbers,base,quotes=None):
    p = outcome_probabilities(field,base)
    q,ix,tickets = forecast(field,numbers,p)
    edges = field.candidate_edges[ix]
    market = pair_marginals(field,outcome_probabilities(field,{'spec':'market'}))[edges]
    relative = q[ix]/market
    mask = (field.edges[:,:,None]==edges[None,None,:]).any(axis=1)
    c2,c3 = [p[mask[:,:k].any(1)].sum() for k in (2,3)]
    ratio = relative[:2].mean()
    if not np.allclose(p@mask,q[ix]) or not 0<c2<=c3+1e-12:
        raise ValueError('joint marginal mismatch')
    data = dict(tickets=tickets,chance2=c2,chance3=c3,relative2=ratio,relativeThird=relative[2],
                add=add_third(c2,c3,ratio,relative[2]),
                enter=c2>=CUTS['chance'] and ratio>=CUTS['relative'])
    if quotes is not None:
        low = np.array([quotes[t][0] for t in tickets])
        data.update(price_decision(q[ix],low,mask,p))
    return data,ix


def wide(args,entries):
    quotes = {}
    for root in args.pilot:
        for file in (root/'reports/20261212/jra_wide_pilot').glob('*/'+CAPTURE_NAME):
            raw = validate_capture(read(file),'2026-12-12')
            quotes[file.parent.name] = prices(raw['officialWide'])
    if len(quotes)!=19:
        raise ValueError('official quote coverage')
    model = frozen_models()['coherentV2']
    def make(rid,day,field,numbers,truth,base,unused):
        plan,ix = wide_pick(field,numbers,base,quotes.get(rid))
        yield dict(raceID=rid,day=day,hit2=int(truth[ix[:2]].any()),hit3=int(truth[ix].any()),**plan)
    frame = pd.read_parquet(args.cache/'full26.parquet')
    source = pd.read_parquet(args.cache/'pairs26.parquet')
    rows = []
    for field in build_races(frame,source):
        f = source.iloc[field.pair_rows]
        rows.extend(make(f.raceID.iloc[0],str(field.day.date()),field,f[['a','b']].to_numpy(),
                         f.hit.to_numpy(bool),model,None))
    all26 = pd.DataFrame(rows)
    saved = replay(args,entries.assign(id=entries['レースID']),None,model,None,forecast_fn=make)
    old = pd.read_csv(PREV/'wide_cards.csv',dtype={'raceID':str}).query('model=="baseline"').set_index('raceID')
    paid = all26[all26.raceID.isin(old.index)].copy()
    if (len(all26),len(paid),len(saved))!=(2829,336,79) or set(paid.raceID)&set(saved.raceID):
        raise ValueError('sample drift')
    for group,f in [('paid',paid),('saved',saved)]:
        archived = old.loc[f.raceID].reset_index()
        f.reset_index(drop=True,inplace=True)
        if (not archived.group.eq(group).all() or not f.day.eq(archived.day).all()
                or f.tickets.tolist()!=archived.tickets.apply(ast.literal_eval).tolist()):
            raise ValueError('archived picks changed')
        for k in ['2','3']:
            if not f['hit'+k].eq(archived['hit'+k]).all():
                raise ValueError('hit mismatch')
            if group=='saved' and not f['paid'+k].eq(archived['paid'+k]).all():
                raise ValueError('receipt mismatch')
            f['paid'+k]=archived['paid'+k]
        f['group']=group
    official = saved[saved.raceID.isin(quotes)].copy()
    if len(official)!=19:
        raise ValueError('missing price replay')
    rows = []
    for name,f in [('all',all26),('paid',paid),('saved',saved),('official',official)]:
        for gate in [False,True]:
            t = f[f.enter] if gate else f
            for mode,add in [('two',np.zeros(len(t),bool)),('three',np.ones(len(t),bool)),('select',t['add'])]:
                hit = np.where(add,t.hit3,t.hit2)
                rule = ('gate-' if gate else '')+mode
                if name=='all':
                    s = dict(group=name,rule=rule,total=len(f),entered=len(t),hits=hit.sum(),hitPct=100*hit.mean())
                else:
                    b = 3*t.paid2
                    s = scores(name,rule,t.day,np.where(add,2*t.paid3,b),b)
                    s['total']=len(f)
                rows.append(dict(**s,third=int(np.sum(add))))
    value = np.where(official.priceCount==3,2*official.paid3,3*official.paid2)
    for name,mask in [('price',np.ones(len(official),bool)),('price-gated',official.priceEntry.eq(True))]:
        s = scores('official',name,official.day,np.where(mask,value,np.nan),
                   np.where(mask,3*official.paid2,np.nan))
        s.update(third=int(official.priceCount[mask].eq(3).sum()),
                 predictedHits=official.projectedHit[mask].sum(),predictedProfit=official.projectedProfit[mask].sum())
        rows.append(s)
    write(rows,args.report/'wide.csv')
    write(pd.concat([paid,saved],ignore_index=True),args.report/'wide_ledger.csv')


def joint_prob(score, ix):
    peak = np.zeros(ix.max()+1)
    np.maximum.at(peak,ix,score)
    v = np.exp(score-peak[ix])
    return v/(np.exp(-peak)+np.bincount(ix,weights=v))[ix]


def parts(d,ai):
    mass = d.groupby('id').market.transform('sum')
    if not d.market.gt(0).all() or not mass.lt(1).all():
        raise ValueError('bad market probability')
    x = [np.log(d.market),mass,d.groupby('id').number.transform('size')]
    if ai:
        x.extend([np.log(d.prior/d.market),np.log(d.pace/d.market)])
    return np.column_stack(x), np.log(d.market/(1-mass)).to_numpy(), pd.factorize(d.id)[0]


def fit_joint(d,ai):
    a,offset,ix = parts(d,ai)
    center,scale = a.mean(0),np.maximum(a.std(0),1e-6)
    z = np.column_stack([np.ones(len(d)),(a-center)/scale])
    y = d.win.to_numpy(float)
    if np.bincount(ix,weights=y).max()>1:
        raise ValueError('multiple winners')
    def objective(w):
        s = offset+z@w
        p = joint_prob(s,ix)
        out = np.maximum(1-np.bincount(ix,weights=p),1e-15)
        pen = np.r_[0,10*w[1:]]
        return -np.log(out).sum()-s@y+0.5*w@pen,z.T@(p-y)+pen
    opt = minimize(objective,np.zeros(z.shape[1]),jac=True,method='L-BFGS-B')
    if not opt.success:
        raise ValueError(opt.message)
    return dict(ai=ai,center=center.tolist(),scale=scale.tolist(),coef=opt.x.tolist(),
                through=str(d.day.max().date()))


def infer(d,spec):
    if pd.Timestamp(spec['through'])>=d.day.min():
        raise ValueError('date overlap')
    x,offset,ix = parts(d,spec['ai'])
    return joint_prob(offset+np.column_stack([np.ones(len(d)),(x-spec['center'])/spec['scale']])@spec['coef'],ix)


def joint_scores(d):
    blocks=[]
    for year in range(2022,2027):
        old = d[d.year<year]
        cur = d[d.year==year].copy()
        for key,ai in [('oddsOnly',False),('combined',True)]:
            cur[key] = infer(cur.drop(columns=['win','yen']),fit_joint(old,ai))
        blocks.append(cur)
    return pd.concat(blocks,ignore_index=True)


def reprice(d,col):
    # All runners outside the frozen outsider set retain relative market shares.
    key = d.id
    residual = 1-d.groupby('id')[col].transform('sum')
    market_rest = 1-d.groupby('id').market.transform('sum')
    new_rest = 1-(d.market*d.odds/d.estimate).groupby(key).transform('sum')
    mass = d[col]*d.odds/d.estimate
    if not (new_rest.gt(0)&market_rest.gt(0)&residual.gt(0)).all():
        raise ValueError('invalid rest mass')
    return mass/(mass.groupby(key).transform('sum')+residual*new_rest/market_rest)


def log_scores(d,col):
    p = d[col].to_numpy()
    ix = pd.factorize(d.id)[0]
    outside = 1-np.bincount(ix,weights=p)
    y = d.win.to_numpy()
    other = 1-np.bincount(ix,weights=y)
    if min(outside)<=0 or min(p)<=0 or min(other)<0:
        raise ValueError('bad class probability')
    brier = (outside-other)**2+np.bincount(ix,weights=(p-y)**2)
    loss = -other*np.log(outside)-np.bincount(ix,weights=y*np.log(p))
    return np.stack([brier,loss],axis=1)


def runner_prices(args,h,races):
    recent = h[h.日付>END].rename(columns={'レースID':'id','馬番':'number','日付':'day',
        '単勝オッズ':'odds','人気':'popularity'}).copy()
    frames = []
    for day,f in recent.groupby('day'):
        path = args.results/(day.strftime('%Y%m%d')+'.json')
        if not path.exists():
            path = args.results/'reports'/day.strftime('%Y%m%d')/'ResultData.json'
        records = {x['raceID']:x for x in read(path)}
        for rid,g in f.groupby('id'):
            rec=records[rid]
            result = pd.DataFrame(rec['horses']).set_index('number',verify_integrity=True)
            if (set(g.number)!=set(result.index) or rec['raceDate']!=str(day.date())
                    or result.index[result.finishPosition.eq(1)].tolist()!=[races.at[rid,'winner']]
                    or any(not k.startswith(result.at[n,'name']+'_') for n,k in zip(g.number,g.馬キー))):
                raise ValueError('result identity mismatch')
            g = g.copy()
            g['final'] = g.number.map(result.finalOdds).astype(float)
            if not g.final.gt(0).all():
                g['final']=np.nan
            frames.append(g)
    recent=pd.concat(frames)
    estimates=[]
    for day,f in recent.groupby('day'):
        past=recent[recent.day.lt(day)&recent.final.notna()]
        if len(past):
            f=f.drop(columns='final').copy()
            f['estimate']=closing(f,fit_price(past))
            estimates.append(f[['id','number','estimate']])
    return pd.concat(estimates)


def ranked(d,col,price):
    f = d.sort_values([col,'odds','number'],ascending=[False,True,True]).copy()
    f['ev']=f[col]*f[price]
    i = f.groupby('id').cumcount()
    a,b = [f[i==k].set_index('id').sort_index() for k in [0,1]]
    if not a.index.equals(b.index):
        raise ValueError('missing second runner')
    bets = pd.DataFrame(dict(day=a.day,first=a.number,second=b.number,ev1=a.ev,ev2=b.ev,
                        firstPaid=a.yen,secondPaid=b.yen,firstProb=a[col],secondProb=b[col]))
    return bets


def allocation(f):
    # Limit to the two highest win probabilities. If only one qualifies, it gets the full budget.
    a,b = f.ev1.ge(1),f.ev2.ge(1)
    one = f.firstPaid*6
    two = (f.firstPaid+f.secondPaid)*3
    select = np.select([a&b,a,b],[two,one,6*f.secondPaid],default=np.nan)
    return dict(one=one,two=two,select=pd.Series(select,index=f.index))



def audit_table(f, value, name, ref=None):
    pay = pd.Series(np.asarray(value,float),index=f.index)
    s = scores(name,'audit',f.day,pay)
    z = pd.DataFrame(dict(stake=600*pay.notna().astype(int),paid=pay.fillna(0),hit=pay.gt(0).astype(int),
                          day=f.day),index=f.index)
    if ref is not None:
        z['refstake']=ref.notna().astype(int)*600
        z['refpaid']=ref.fillna(0)
    b = z.groupby('day').sum()
    s['days']=len(b)
    s['winningDays']=int((b.paid>b.stake).sum())
    s['activeDays']=int((b.stake>0).sum())
    s['netLessBestDay']=s['net']-int((b.paid-b.stake).max())
    path = np.r_[0,(b.paid-b.stake).cumsum().to_numpy()]
    s['drawdownDayClose']=int(np.max(np.maximum.accumulate(path)-path))
    if b.stake.sum()>0 and len(b)>1:
        rng = np.random.default_rng(20261213)
        a = np.vstack([b.to_numpy()[rng.integers(len(b),size=(100,len(b)))].sum(1) for _ in range(50)])
        v = pd.DataFrame(a,columns=b.columns)
        ratio = 100*v.paid/v.stake.replace(0,np.nan)
        s['roiLow'],s['roiHigh']=ratio.quantile([.025,.975])
        if ref is not None:
            diff = ratio-100*v.refpaid/v.refstake.replace(0,np.nan)
            s['diffLow'],s['diffHigh']=diff.quantile([.025,.975])
    return s


def audits(hist,path):
    rows=[]
    prior=ranked(hist,'prior','odds')
    current=ranked(hist,'combined','odds')
    ref=allocation(prior)['select']
    val=allocation(current)['select']
    flags = current.ev1.ge(1).astype(int)+current.ev2.ge(1).astype(int)
    rows.append(audit_table(prior,ref,'old'))
    rows.append(audit_table(current,val,'new',ref))
    for key,mask in [('one',flags==1),('two',flags==2),('without2025',current.day.dt.year!=2025),
                     ('early',current.day.dt.year<=2024),('late',current.day.dt.year>=2025),
                     ('both',ref.notna()&val.notna()),('newOnly',ref.isna()&val.notna()),
                     ('oldOnly',ref.notna()&val.isna())]:
        if mask.any():
            rows.append(audit_table(current[mask],(ref if key=='oldOnly' else val)[mask],key))
    dual=current[flags==2]
    rows.append(audit_table(dual,dual.firstPaid*6,'two_firstOnly'))
    rows.append(audit_table(dual,dual.secondPaid*6,'two_secondOnly'))
    rows.append(audit_table(dual,3*(dual.firstPaid+dual.secondPaid),'two_equal',6*dual.firstPaid))
    rows.append(audit_table(dual,5*dual.firstPaid+dual.secondPaid,'two_weighted',6*dual.firstPaid))
    common=val.notna()
    selected=current[common]
    for model in ['market','prior','combined']:
        comp=ranked(hist,model,'odds').loc[selected.index]
        same=np.where(flags[common]==2,3*(comp.firstPaid+comp.secondPaid),6*comp.firstPaid)
        rows.append(audit_table(comp,same,'sameCount_'+model))
    for factor in [0.95,0.90]:
        f=current.copy()
        f[['ev1','ev2']]*=factor
        rows.append(audit_table(f,allocation(f)['select'],'requireMargin'+str(factor)))
    x=current[common].copy()
    x['returnYen']=val[common].astype(int)
    x['count']=flags[common]
    x['expectedHits']=x.firstProb*x.ev1.ge(1)+x.secondProb*x.ev2.ge(1)
    x['marketHits']=0.0
    for side in ['first','second']:
        m=hist.set_index(['id','number']).market
        key=pd.MultiIndex.from_arrays([x.index,x[side]])
        x['marketHits']+=m.loc[key].to_numpy()*x['ev1' if side=='first' else 'ev2'].ge(1)
    write(x.groupby(x.day.dt.year).agg(races=('count','size'),expected=('expectedHits','sum'),
        market=('marketHits','sum'),actual=('returnYen',lambda v:(v>0).sum())).reset_index(),path/'calibration.csv')
    for year,sub in x.groupby(x.day.dt.year):
        write(sub.reset_index(),path/f'win_{year}.csv')
    wide=pd.read_csv(path/'wide_ledger.csv')
    for name,w in wide.groupby('group'):
        payout=3*w.paid2
        gated=payout.where(w.enter)
        rows.append(audit_table(w,gated,'wide_'+name,payout))
        days=w.assign(stake=600*w.enter,returned=gated.fillna(0),wins=gated.gt(0)).groupby('day')
        write(days.agg(n=('enter','sum'),hits=('wins','sum'),stake=('stake','sum'),paid=('returned','sum')).reset_index(),
              path/f'wide_{name}.csv')
    write(rows,path/'audit.csv')



def prepared(h):
    return pace_features(h).rename(columns={'日付':'day','レースID':'id','馬番':'number',
                                            '単勝オッズ':'odds','人気':'popularity'})


def predict_frozen(field,spec):
    if field.id.nunique()!=1 or not field.day.dt.year.eq(2026).all():
        raise ValueError('invalid field')
    a=ordered(field,spec)
    if a.empty:
        return a
    a['pace']=ordered(field,{'rank':spec['pace']}).prior
    a['combined']=infer(a,spec['joint'])
    return a


def export_spec(h,panel,path):
    h0=pace_features(h)
    sample,r=race_features(h0[h0.日付.dt.year.lt(2026)].copy(),start=2015)
    r['full']=r.raw
    prior=read(PREV/'win_model.json')
    spec=dict(history=HISTORY_SHA,rank=prior['rank'],price=prior['price'],pace={},
              joint=fit_joint(panel[panel.year<2026],True))
    rank_dogs(sample,r,2025,extra=PACE,export=spec['pace'])
    current=h0[h0.日付>END].rename(columns={'日付':'day','レースID':'id','馬番':'number',
                                              '単勝オッズ':'odds','人気':'popularity'})
    shadow=pd.concat([predict_frozen(g,spec) for _,g in current.groupby('id')])
    cols=['prior','pace','combined']
    raw=panel[panel.year==2026].copy()
    raw['combined']=infer(raw,spec['joint'])
    a,b=[t.set_index(['id','number']).sort_index() for t in [shadow,raw[raw.day>END]]]
    if not a.index.equals(b.index) or not np.allclose(a[cols],b[cols],rtol=0,atol=1e-10):
        raise ValueError('frozen inference drift')
    (path/'joint_model.json').write_text(json.dumps(spec,indent=2,allow_nan=False)+'\n')


def win(args,h,settled,races,panel=None):
    if panel is None:
        panel = predictions(h,settled,races)
    export_spec(h,panel,args.report)
    d = joint_scores(panel)
    hist = d[d.day<=END].copy()
    audits(hist,args.report)
    recent = d[d.day>END].copy()
    later = recent.merge(runner_prices(args,h,races),on=['id','number'],validate='one_to_one')
    if (hist.id.nunique(),recent.id.nunique(),later.id.nunique())!=(14528,77,67):
        raise ValueError('unexpected scope')
    later['joint'] = reprice(later,'combined')
    later['priorJoint'] = reprice(later,'prior')
    old = pd.read_csv(PREV/'win_ledger.csv',dtype={'id':str}).query('rule=="single"').set_index('id').sort_index()
    actual = ranked(later,'prior','estimate')
    if (not actual.index.equals(old.index) or not (actual.firstPaid*6).eq(old.paid).all()
            or not np.allclose(actual.ev1,old.closingEV) or
            actual['first'].tolist()!=[ast.literal_eval(x)[0] for x in old.numbers]):
        raise ValueError('win replay changed')
    reports,losses,ledger,annual=[],[],[],[]
    for group,t in [('history',hist),('saved',recent),('drift',later)]:
        models = ['market','oddsOnly','prior','combined'] if group!='drift' else ['prior','priorJoint','combined','joint']
        ref = log_scores(t,'prior')
        for model in models:
            errors = log_scores(t,model)
            n = len(errors)
            days = t.drop_duplicates('id').day.to_numpy()
            daily = pd.DataFrame(dict(day=days,d=errors[:,1]-ref[:,1],n=1)).groupby('day').sum()
            ix = np.random.default_rng(20261213).integers(len(daily),size=(3000,len(daily)))
            lo,hi = np.quantile(daily.d.to_numpy()[ix].sum(1)/daily.n.to_numpy()[ix].sum(1),[.025,.975])
            losses.append(dict(group=group,model=model,races=n,brier=errors[:,0].mean(),logLoss=errors[:,1].mean(),
                               logDiff=(errors-ref)[:,1].mean(),low=lo,high=hi,expected=t[model].sum(),won=t.win.sum()))
            for price in (['estimate'] if model in ['joint','priorJoint'] else ['odds','estimate'] if group=='drift' else ['odds']):
                f = ranked(t,model,price)
                if group!='history':
                    ledger.append(f.reset_index().assign(group=group,model=model,price=price))
                for rule,value in allocation(f).items():
                    s = scores(group,rule,f.day,value)
                    s.update(model=model,price=price)
                    reports.append(s)
                    if group=='history':
                        for year,r in f.groupby(f.day.dt.year):
                            annual.append(dict(**scores(str(year),rule,r.day,allocation(r)[rule]),model=model))
    write(reports,args.report/'win.csv')
    write(losses,args.report/'loss.csv')
    write(annual,args.report/'year.csv')
    write(pd.concat(ledger),args.report/'win_ledger.csv')


def options():
    parser=argparse.ArgumentParser()
    for k in ['history','book','snapshots','cache','results']:
        parser.add_argument('--'+k,type=Path,required=True)
    parser.add_argument('--pilot',type=Path,nargs='+',required=True)
    parser.add_argument('--report',type=Path,default=REPORT)
    args=parser.parse_args()
    args.output=ROOT/'longshot_win_portfolio_20261212'
    args.receipts=ROOT/'wide_pair_support_20261212/payments.json'
    return args


if __name__=='__main__':
    args=options()
    args.report.mkdir(parents=True,exist_ok=True)
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=HISTORY_SHA:
        raise ValueError('unexpected history')
    settled,races,entries = frozen_inputs(args)
    wide(args,entries)
    win(args,prior_features(pd.read_parquet(args.history),entries),settled,races)
