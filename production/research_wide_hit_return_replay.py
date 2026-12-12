"""Replay a fixed-budget hit/return challenger on verified official Wide snapshots."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np

from aligned_portfolio_review import wide_results
from evaluate_longshot_top3_v2 import aligned_candidates
from inspect_frozen_win_probabilities import official_podium
from jra_wide_pilot import validate_capture, frozen_models, MODEL_SHA256
from longshot_top3_v2_runtime import validate_record, model_spec, path_for
from research_longshot_wide_odds_replay import frozen_coherent_field, prices
from research_longshot_wide_coherent import outcome_probabilities
from train_longshot_top3 import odds_underdog
from wide_hit_return_challenger import optimize


def replay(book,snapshots):
    audit=json.loads((book/'AlignedPortfolioReview.json').read_text())
    if audit['projectionState']!='verified' or audit['aligned']['countsAreCurrent'] is not True:
        raise ValueError('verified audit required')
    by_id={(r['raceDate'],r['raceID']):r for r in audit['races']}
    exclusions={(r['raceDate'],r['raceID']) for r in audit['quality']['resultExclusions']}
    models=frozen_models();spec=model_spec();rows=[]
    paths=sorted((book/'reports').glob('**/JRAWidePilotCapture.json'))
    seen=set()
    for path in paths:
        raw=path.read_bytes();record=json.loads(raw)
        day=record['prediction']['raceDate'];rid=record['prediction']['raceID']
        if (day,rid) in seen:
            raise ValueError('duplicate pilot race')
        seen.add((day,rid));validate_capture(record,day)
        row={'raceID':rid,'date':day,'captureSHA256':hashlib.sha256(raw).hexdigest(),
             'captureFingerprint':record['fingerprint'],'quoteStatus':record['quoteStatus']}
        if record['quoteStatus']!='verifiedAtDecision':
            row['state']='no_verified_quote';rows.append(row);continue
        saved=json.loads(path_for(snapshots,day,rid).read_text())
        validate_record(saved,day,rid,spec)
        if saved['recordFingerprint']!=record['longshotFingerprint']:
            raise ValueError('longshot source differs from original pilot')
        race=record['prediction'];aligned_candidates(race,saved)
        horses=sorted(race['horses'],key=lambda h:h['number'])
        short=odds_underdog([h['popularity'] for h in horses],[h['odds'] for h in horses])
        field,pairs=frozen_coherent_field(race,horses,short,saved)
        quotes=prices(record['officialWide'])
        if set(quotes)!=set(map(tuple,pairs)):
            raise ValueError('incomplete full-field official prices')
        lower=np.array([quotes[tuple(pair)][0] for pair in pairs])
        p=outcome_probabilities(field,models['coherentV2'])
        plan=optimize(field.edges,p,pairs,field.candidate_edges,lower,count=3)
        row.update(plan)
        if plan['state']=='selected':
            original=record['oddsFilteredCards']['coherentV2/pairRank']['tickets']
            original_pairs=sorted([[t['a'],t['b']] for t in original])
            if sorted(plan['baseline']['pairs'])!=original_pairs:
                raise ValueError('baseline differs from original pre-post pilot')
            result=by_id.get((day,rid))
            if result and result['resultState']=='matched' and (day,rid) not in exclusions:
                podium=official_podium(result['actualFinish'],[h['number'] for h in horses],3,rid)
                payouts=wide_results(book,race,podium)
                if payouts:
                    for name in ('baseline','challenger'):
                        selected=plan[name]['pairs']
                        keys=[f'{a:02}{b:02}' for a,b in selected]
                        if all(key in payouts for key in keys):
                            ret=sum(payouts[key][1] for key in keys)
                            row[name]['settledPayoutYen']=ret
                            row[name]['settledHit']=ret>0
        rows.append(row)
    return {'version':'wide-hit-return-challenger-v1','researchOnly':True,
            'productionChanged':False,'prospectiveChallengerRecords':0,
            'frozenProbabilityModelSHA256':MODEL_SHA256,'sourceAuditAtJST':audit['generatedAtJST'],
            'pilotFilesInspected':len(paths),'rows':rows,
            'limitations':['Challenger selected after outcomes on previously frozen inputs; not prospective.',
                           'Predicted expected return uses quoted lower odds, not guaranteed closing payouts.',
                           'Historical final-odds cohorts cannot validate this policy without timestamped Wide prices.']}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--book',type=Path,required=True)
    p.add_argument('--snapshots',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();result=replay(a.book,a.snapshots)
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()
