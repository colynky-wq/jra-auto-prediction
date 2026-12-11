"""Descriptive robustness of frozen Wide ticket ranks; never chooses a policy."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def validate(frame):
    required = {'date', 'raceID', 'model', 'policy', 'ticket', 'a', 'b',
                'pairProbability', 'hit', 'payout'}
    if not required <= set(frame) or frame.empty:
        raise ValueError('complete settled ticket evidence required')
    if frame[list(required)].isna().any().any():
        raise ValueError('missing ticket evidence')
    if not frame.policy.eq('pairRank').all():
        raise ValueError('rank-prefix analysis requires pairRank')
    if not frame.raceID.str.fullmatch(r'\d{12}').all():
        raise ValueError('invalid race ID')
    pd.to_datetime(frame.date, format='%Y-%m-%d', errors='raise')
    if frame.groupby('raceID').date.nunique().ne(1).any():
        raise ValueError('ambiguous race day')
    for col in ('ticket', 'a', 'b', 'pairProbability', 'payout'):
        if not np.isfinite(frame[col]).all():
            raise ValueError('nonfinite evidence')
    for col in ('ticket', 'a', 'b', 'payout'):
        if frame[col].mod(1).ne(0).any():
            raise ValueError('integer evidence required')
    if not (frame.a.ge(1) & frame.a.lt(frame.b) & frame.b.le(18)).all():
        raise ValueError('invalid unordered pair')
    if (not frame.hit.map(lambda x: isinstance(x, (bool, np.bool_))).all()
            or not frame.hit.eq(frame.payout.gt(0)).all() or frame.payout.lt(0).any()):
        raise ValueError('invalid settled outcome')
    if not frame.pairProbability.between(0, 1).all():
        raise ValueError('invalid probability')
    if frame.duplicated(['model', 'raceID', 'a', 'b']).any():
        raise ValueError('duplicate ticket')
    support = set(frame.raceID)
    for _, model in frame.groupby('model'):
        if set(model.raceID) != support:
            raise ValueError('different comparator support')
        for _, race in model.groupby('raceID'):
            race = race.sort_values('ticket')
            if race.ticket.tolist() != [1, 2, 3]:
                raise ValueError('three distinct ranks required')
            if np.any(np.diff(race.pairProbability) > 1e-12):
                raise ValueError('ticket ranks are not probability descending')
    outcomes = frame.groupby(['date', 'raceID', 'a', 'b'])[['hit', 'payout']].nunique()
    if outcomes.ne(1).any().any():
        raise ValueError('conflicting shared-ticket outcome')


def summary(part):
    """Retain the original denominator when stressing the largest returns."""
    n = part.raceID.nunique()
    variants = []
    for count in (1, 2, 3):
        selected = part[part.ticket.le(count)]
        race = selected.groupby(['date', 'raceID']).agg(payout=('payout', 'sum'), hit=('hit', 'max'))
        total, stake = int(race.payout.sum()), n * count * 100
        daily = race.groupby(level='date').agg(payout=('payout', 'sum'), races=('payout', 'size'), hits=('hit', 'sum'))
        leave = []
        for day, row in daily.iterrows():
            remaining = n - int(row.races)
            leave.append({'omittedDay': day, 'remainingRaces': remaining,
                          'returnPct': 100 * (total - int(row.payout)) / (remaining * count * 100)
                          if remaining else None})
        sensitivity = []
        ordered = race.reset_index().sort_values(['payout', 'date', 'raceID'], ascending=[False, True, True])
        for k in (1, 3):
            dropped = ordered.head(k)
            removed = int(dropped.payout.sum())
            sensitivity.append({'zeroedLargestReturnRaces': len(dropped),
                                'raceIDs': dropped.raceID.tolist(), 'removedPayoutYen': removed,
                                'originalStakeYen': stake, 'returnPct': 100 * (total - removed) / stake})
        variants.append({'ticketsPerRace': count, 'races': n, 'days': len(daily),
                         'stakeYen': stake, 'payoutYen': total, 'profitYen': total-stake,
                         'returnPct': 100*total/stake, 'hitRaces': int(race.hit.sum()),
                         'profitableRaces': int(race.payout.gt(count*100).sum()),
                         'torigamiRaces': int((race.payout.gt(0)&race.payout.lt(count*100)).sum()),
                         'perDay': [{'date': day, 'races': int(row.races), 'hits': int(row.hits),
                                     'payoutYen': int(row.payout),
                                     'returnPct': 100*row.payout/(row.races*count*100)}
                                    for day,row in daily.iterrows()],
                         'leaveOneDayOut': leave, 'zeroTopReturnSensitivity': sensitivity})
    increments = []
    for count in (2, 3):
        previous, current = variants[count-2:count]
        rank = part[part.ticket.eq(count)]
        increments.append({'addedRank': count, 'additionalStakeYen': n*100,
                           'additionalPayoutYen': int(rank.payout.sum()),
                           'incrementalProfitYen': current['profitYen']-previous['profitYen'],
                           'incrementalReturnPct': 100*rank.payout.sum()/(n*100),
                           'additionalHitRaces': current['hitRaces']-previous['hitRaces']})
    return {'variants': variants, 'increments': increments}


def analyze(t10, final):
    for frame in (t10, final):
        validate(frame)
    if set(t10.model) != {'market', 'coherentV2'} or 'coherentV2' not in set(final.model):
        raise ValueError('required frozen comparators missing')
    outcomes = pd.concat([t10, final]).groupby(['date', 'raceID', 'a', 'b'])[['hit','payout']].nunique()
    if outcomes.ne(1).any().any():
        raise ValueError('conflicting cross-timing outcome')
    dates = pd.concat([t10, final]).groupby('raceID').date.nunique()
    if dates.ne(1).any():
        raise ValueError('cross-timing race day mismatch')
    overlap = sorted(set(t10.raceID) & set(final.raceID))
    groups = {'frozenT10Replay': t10, 'historicalFinalOdds': final,
              'historicalFinalOddsExcludingT10': final[~final.raceID.isin(t10.raceID)]}
    cohorts = {}
    for name, frame in groups.items():
        cohorts[name] = {'races': frame.raceID.nunique(), 'days': frame.date.nunique(),
                         'raceIDs': sorted(frame.raceID.unique()),
                         'models': {m: summary(g) for m,g in frame.groupby('model')}}
    paired = []
    for count in (1,2,3):
        race = t10[t10.ticket.le(count)].groupby(['date','raceID','model']).payout.sum().unstack()
        diff = race.coherentV2-race.market
        daily = diff.groupby(level='date').sum()
        paired.append({'ticketsPerRace':count, 'payoutDifferenceYen':int(diff.sum()),
                       'aiHigherRaces':int(diff.gt(0).sum()), 'equalRaces':int(diff.eq(0).sum()),
                       'aiLowerRaces':int(diff.lt(0).sum()),
                       'perDay':[{'date':d,'differenceYen':int(v)} for d,v in daily.items()],
                       'leaveOneDayOut':[{'omittedDay':d,'remainingDifferenceYen':int(diff.sum()-v)}
                                         for d,v in daily.items()]})
    return {'version':'wide-ticket-robustness-v1', 'researchOnly':True,
            'promotionApproved':False, 'overlapRaces':len(overlap), 'overlapRaceIDs':overlap,
            'cohorts':cohorts, 'pairedMarketComparisonT10':paired,
            'interpretation':[
                'Retrospective replay from pre-race inputs is not prospective ticket performance.',
                'Final-odds and T-10 cohorts have different dates and information; do not pool them.',
                'Removing overlap removes repeated race identities, not model-selection bias.',
                'Top-return zeroing is a fixed-stake sensitivity, not a forecast or confidence interval.',
                'No confidence interval or candidate selection is made on these few observed race days.',
                'One, two and three ticket prefixes retain the existing ranking; no fitted thresholds.',
                'Wide prices at decision are not used here; no expected-value claim or betting change.'
            ]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--t10',type=Path,required=True)
    p.add_argument('--final',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    frames=[pd.read_csv(f,dtype={'date':str,'raceID':str}) for f in (a.t10,a.final)]
    result=analyze(*[f[f.policy.eq('pairRank')].copy() for f in frames])
    result['sources']={label:{'filename':f.name,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()}
                       for label,f in [('t10',a.t10),('final',a.final)]}
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


if __name__ == '__main__':
    main()
