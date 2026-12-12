"""Coherent Wide challenger fitted to pair outcomes, with chronological selection."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.sparse import csr_matrix

from research_longshot_wide_coherent import (
    build_races, fit as fit_set_model, outcome_probabilities, pair_marginals,
    softmax_by_race, probability_of_any,
)

OBJECTIVES = ('pairLogloss', 'marketWeightedPairLogloss')
PENALTIES = (.0001, .001, .01)
FEATURE_COUNT = 6


class PairObjective:
    def __init__(self, races, objective):
        if objective not in OBJECTIVES:
            raise ValueError('unregistered objective')
        if not races or any(r.day.year != 2025 or r.observed is None for r in races):
            raise ValueError('training restricted to observed 2025 races')
        raw = np.concatenate([r.features[:, :FEATURE_COUNT] for r in races])
        self.mean = raw.mean(axis=0)
        self.scale = np.maximum(raw.std(axis=0), 1e-8)
        self.x = (raw-self.mean)/self.scale
        self.base = raw[:,0]
        self.sizes = np.array([len(r.features) for r in races])
        self.starts = np.r_[0,self.sizes.cumsum()[:-1]]
        rows, cols, labels, weights = [], [], [], []
        pair_offset = 0
        for r, start in zip(races,self.starts):
            mapping = np.full(r.pair_count,-1,dtype=int)
            mapping[r.candidate_edges] = np.arange(len(r.candidate_edges))+pair_offset
            mapped = mapping[r.edges]
            t, e = np.nonzero(mapped>=0)
            rows.extend(mapped[t,e]); cols.extend(start+t)
            labels.extend(np.isin(r.candidate_edges,r.edges[r.observed]).astype(float))
            w=np.ones(len(r.candidate_edges))
            if objective=='marketWeightedPairLogloss':
                p=outcome_probabilities(r,{'spec':'market'})
                w=pair_marginals(r,p)[r.candidate_edges]
            weights.extend(w/w.sum()/len(races))
            pair_offset += len(r.candidate_edges)
        self.incidence=csr_matrix((np.ones(len(rows)),(rows,cols)),shape=(pair_offset,len(raw)))
        self.y=np.array(labels)
        self.w=np.array(weights)

    def loss(self,beta,penalty):
        p,_=softmax_by_race(self.base+self.x@beta,self.starts,self.sizes)
        q=np.clip(self.incidence@p,1e-12,1-1e-12)
        loss=-np.sum(self.w*(self.y*np.log(q)+(1-self.y)*np.log1p(-q)))
        u=self.incidence.T@(self.w*(q-self.y)/(q*(1-q)))
        average=np.add.reduceat(p*u,self.starts)
        derivative=p*(u-np.repeat(average,self.sizes))
        gradient=self.x.T@derivative+penalty*beta
        return float(loss+.5*penalty*(beta@beta)),gradient

    def fit(self,penalty,objective):
        opt=minimize(self.loss,np.zeros(FEATURE_COUNT),args=(penalty,),jac=True,
                     method='L-BFGS-B',options={'ftol':1e-12,'gtol':1e-8,'maxiter':200})
        if not opt.success or not np.isfinite(opt.x).all():
            raise ValueError('pair optimization failed: '+str(opt.message))
        return {'spec':'coherentV2','trainingObjective':objective,'penalty':penalty,
                'mean':self.mean.tolist(),'scale':self.scale.tolist(),
                'coefficients':opt.x.tolist(),'optimizationLoss':float(opt.fun)}


def evaluate(races, pairs, model):
    rows=[]
    for r in races:
        frame=pairs.iloc[r.pair_rows]
        p=outcome_probabilities(r,model)
        q=pair_marginals(r,p)[r.candidate_edges]
        actual=frame.hit.to_numpy(float)
        if not np.isfinite(q).all() or not np.isclose(pair_marginals(r,p).sum(),3):
            raise ValueError('invalid coherent probability')
        rank=np.argsort(-q,kind='stable')
        row={'raceID':str(frame.raceID.iloc[0]),'date':str(pd.Timestamp(r.day).date()),
             'brier':float(np.mean((q-actual)**2)),
             'logloss':float(np.mean(-actual*np.log(np.clip(q,1e-12,1))-(1-actual)*np.log1p(-np.clip(q,0,1-1e-12))))}
        for count in (1,2,3):
            pick=rank[:count]
            row[f'hit{count}']=int(actual[pick].any())
            row[f'probability{count}']=probability_of_any(r.edges,p,r.candidate_edges[pick])
            row[f'pairs{count}']=[[int(frame.a.iloc[i]),int(frame.b.iloc[i])] for i in pick]
        rows.append(row)
    f=pd.DataFrame(rows)
    summary={'races':len(f),'days':f.date.nunique(),'equalRaceBrier':float(f.brier.mean()),
             'equalRaceLogloss':float(f.logloss.mean()),
             'racesHit':{str(k):int(f[f'hit{k}'].sum()) for k in (1,2,3)}}
    return summary,f


def select(rows):
    """Select only on 2025: maximum three-ticket hits subject to calibration guard."""
    baseline=next(x for x in rows if x['name']=='baseline')
    eligible=[x for x in rows if x['equalRaceBrier']<=baseline['equalRaceBrier']
              and x['equalRaceLogloss']<=baseline['equalRaceLogloss']]
    return min(eligible,key=lambda x:(-x['racesHit']['3'],x['equalRaceBrier'],x['name']))


def settle(records,payouts):
    if payouts.duplicated(['raceID','a','b']).any():
        raise ValueError('duplicate payout identity')
    if not np.isfinite(payouts.payout).all() or (payouts.payout<0).any():
        raise ValueError('invalid payout evidence')
    if 'hit' in payouts and not payouts.hit.astype(bool).eq(payouts.payout.gt(0)).all():
        raise ValueError('payout hit evidence mismatch')
    lookup={(str(r.raceID),int(r.a),int(r.b)):float(r.payout) for r in payouts.itertuples()}
    output=[]
    by_model={}
    for name,frame in records.items():
        by_model[name]={}
        for row in frame.to_dict('records'):
            values=[]
            for a,b in row['pairs3']:
                v=lookup.get((row['raceID'],a,b))
                values.append(v)
            if all(v is not None and np.isfinite(v) for v in values):
                by_model[name][row['raceID']]={**row,'payouts':values}
    common=set.intersection(*(set(v) for v in by_model.values()))
    for name,rows in by_model.items():
        for rid in sorted(common):
            r=rows[rid]
            for count in (1,2,3):
                ret=sum(r['payouts'][:count])
                if bool(ret>0) != bool(r[f'hit{count}']):
                    raise ValueError('payout / outcome mismatch')
                output.append({'model':name,'raceID':rid,'date':r['date'],'tickets':count,
                               'hit':r[f'hit{count}'],'stake':count*100,'payout':int(ret)})
    frame=pd.DataFrame(output,columns=['model','raceID','date','tickets','hit','stake','payout'])
    result={}
    for (model,count),g in frame.groupby(['model','tickets']):
        result.setdefault(model,{})[str(count)]={'races':len(g),'days':g.date.nunique(),
            'racesHit':int(g.hit.sum()),'stakeYen':int(g.stake.sum()),'payoutYen':int(g.payout.sum()),
            'returnPct':float(100*g.payout.sum()/g.stake.sum())}
    return result,frame


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache',type=Path,required=True)
    p.add_argument('--payouts',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    full25=pd.read_parquet(a.cache/'full25.parquet')
    pair25=pd.read_parquet(a.cache/'pairs25.parquet')
    trainpair=pair25[pair25.date.lt('2025-09-01')].reset_index(drop=True)
    valpair=pair25[pair25.date.ge('2025-09-01')].reset_index(drop=True)
    train,valid=build_races(full25,trainpair),build_races(full25,valpair)
    base_grid=[]
    for m in fit_set_model(train,'coherentV2',(.001,.01,.1)):
        s,_=evaluate(valid,valpair,m);base_grid.append((s,m))
    base_score,base_model=min(base_grid,key=lambda x:x[0]['equalRaceBrier'])
    grid=[{'name':'baseline',**base_score}]
    models={'baseline':base_model}
    for obj in OBJECTIVES:
        loss=PairObjective(train,obj)
        for penalty in PENALTIES:
            name=f'{obj}/{penalty}'
            m=loss.fit(penalty,obj);models[name]=m
            score,_=evaluate(valid,valpair,m)
            grid.append({'name':name,**score})
            print('VALIDATION',json.dumps(grid[-1]),flush=True)
    chosen=select(grid);name=chosen['name'];spec=models[name]
    selection={'grid2025':grid,'selected':chosen,'baselinePenalty':base_model['penalty'],
               'selectionRule':'maximum validation 3-ticket hit count subject to no worse pair Brier and logloss than baseline; ties: Brier then name',
               'lockedBefore2026Evaluation':True}
    (a.output/'selection.json').write_text(json.dumps(selection,indent=2)+'\n')
    print('SELECTION_LOCKED',json.dumps(chosen),flush=True)
    all25=build_races(full25,pair25)
    baseline,=fit_set_model(all25,'coherentV2',[base_model['penalty']])
    candidate=baseline if name=='baseline' else PairObjective(all25,spec['trainingObjective']).fit(spec['penalty'],spec['trainingObjective'])
    frozen={'baseline':baseline,'challenger':candidate}
    (a.output/'models.json').write_text(json.dumps(frozen,indent=2)+'\n')
    # Future evaluation is opened only after selection and coefficient files exist.
    full26=pd.read_parquet(a.cache/'full26.parquet')
    pair26=pd.read_parquet(a.cache/'pairs26.parquet')
    test=build_races(full26,pair26)
    reports,records={},{}
    for label,m in frozen.items():
        reports[label],records[label]=evaluate(test,pair26,m)
    pay=pd.read_csv(a.payouts,dtype={'raceID':str})
    settled,frame=settle(records,pay)
    frame.to_csv(a.output/'settlements.csv',index=False)
    result={'researchOnly':True,'productionChanged':False,'selection':selection,'historical2026':reports,
            'actualPayoutCommonSupport2026':settled,'prospectiveEvidence':False,
            'sources':{f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in [*a.cache.glob('*.parquet'),a.payouts]},
            'limitations':['Final win odds; no fresh Wide decision prices.',
                           '2026 was explored before; no pristine holdout or future-profit claim.',
                           'Payout coverage is an archived subset; missing payouts never become losses.',
                           'No return-based fitting because comparable 2025 pre-race Wide prices/payouts are unavailable.']}
    (a.output/'research.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    for label,f in records.items():
        f.to_json(a.output/f'{label}_races.json',orient='records',indent=2)
    print('RESULT',json.dumps(result),flush=True)


if __name__=='__main__':
    main()
