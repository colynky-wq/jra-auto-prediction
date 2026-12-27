"""Apply pre-2026 pair residuals to coherent Wide distributions."""
import json
import numpy as np
import pandas as pd
from research_longshot_scenarios import (build_races, outcome_probabilities, pair_marginals, forecast,
    replay, wide_summary, frozen_models, attach_payouts, sha, PAYOUT_SHA, save)
from research_longshot_wide_coherent import fit
from research_longshot_reversal import classify


def bins(field,base):
    p = outcome_probabilities(field,base)
    candidate = field.candidate_edges
    q = pair_marginals(field,p)[candidate]
    market = pair_marginals(field,outcome_probabilities(field,{"spec":"market"}))[candidate]
    return p,q,classify(q/market)


def learn(cache):
    year = pd.read_parquet(cache/"full25.parquet")
    pairs = pd.read_parquet(cache/"pairs25.parquet")
    boundary = pd.Timestamp("2025-09-01")
    early = build_races(year,pairs[pairs.date.lt(boundary)].reset_index(drop=True))
    base, = fit(early,"coherentV2",[frozen_models()["coherentV2"]["penalty"]])
    late = pairs[pairs.date.ge(boundary)].reset_index(drop=True)
    races = build_races(year,late)
    if max(x.day for x in early)>=min(x.day for x in races) or max(x.day.year for x in races)!=2025:
        raise ValueError("wide calibration dates overlap")
    pieces = []
    for race in races:
        _,q,b = bins(race,base)
        pieces.append(pd.DataFrame(dict(q=q,actual=late.hit.to_numpy()[race.pair_rows],bin=b)))
    t = pd.concat(pieces).groupby("bin").agg(pairs=("q","size"),expected=("q","sum"),hits=("actual","sum"))
    t["factor"] = (10+t.hits)/(10+t.expected)
    return dict(training=len(early),calibration=len(races),factors=t.factor.to_dict(),audit=t.to_dict("index"))


def revised(field,base,factors):
    original,_,b = bins(field,base)
    ratio = np.ones(field.pair_count)
    ratio[field.candidate_edges] = [factors[key] for key in b]
    adjusted = original*ratio[field.edges].prod(1)
    adjusted /= adjusted.sum()
    if not np.isclose(pair_marginals(field,adjusted).sum(),3) or not np.all(adjusted>0):
        raise ValueError("bad joint distribution")
    return original,adjusted


def make_cards(rid,day,field,numbers,truth,base,factors):
    for name,p in zip(["baseline","pace"],revised(field,base,factors)):
        q,ix,picks = forecast(field,numbers,p)
        yield dict(raceID=rid,day=day,model=name,tickets=picks,brier=((q-truth)**2).mean(),
                   hit2=int(truth[ix[:2]].any()),hit3=int(truth[ix].any()))


def run_wide(args,entries):
    model = learn(args.cache)
    base = frozen_models()["coherentV2"]
    fields = pd.read_parquet(args.cache/"full26.parquet")
    source = pd.read_parquet(args.cache/"pairs26.parquet")
    rows = []
    for field in build_races(fields,source):
        block = source.iloc[field.pair_rows]
        rows.extend(make_cards(block.raceID.iloc[0],str(field.day.date()),field,
                    block[["a","b"]].to_numpy(),block.hit.to_numpy(bool),base,model["factors"]))
    frame = pd.DataFrame(rows)
    path = args.artifact/"longshot_wide_coherent/verified_payout_pairs_2026.csv"
    if sha(path)!=PAYOUT_SHA:
        raise ValueError("changed payment file")
    paid = attach_payouts(frame,pd.read_csv(path,dtype={"raceID":str}))
    fresh = replay(args,entries.assign(id=entries["レースID"]),None,base,model["factors"],forecast_fn=make_cards)
    if (len(frame),len(paid),len(fresh))!=(5658,672,158) or set(paid.raceID)&set(fresh.raceID):
        raise ValueError("changed verification set")
    out = []
    for label,part in [("all",frame),("paid",paid),("saved",fresh)]:
        for r in wide_summary(label,part):
            out.append({key.replace("pace","adjusted"):val for key,val in r.items()})
    save(out,args.report/"wide.csv")
    ledger = pd.concat([paid.assign(group="paid"),fresh.assign(group="saved")])
    ledger["model"]=ledger.model.replace({"pace":"adjusted"})
    save(ledger.drop(columns="brier"),args.report/"wide_cards.csv")
    (args.report/"wide_model.json").write_text(json.dumps(model,indent=2)+"\n")
