"""Use the fixed 2024-25 fast-clock model to route 2026 Wide picks."""
import hashlib

import numpy as np
import pandas as pd
from scipy.special import expit

from research_longshot_scenarios import (
    HISTORY_SHA, KEY, PACE_INPUT, PAYOUT_SHA, attach_payouts, by_race, cards, context,
    eligible_record, frozen_inputs, inputs, options, prior_features, read, replay,
    save, sha, styles, wide_summary,
)


def training_keys(laps, scored, style, expected):
    old = scored[scored.day.dt.year.between(2024,2025)].id.unique()
    valid = [item["raceID"] for path in sorted(laps.glob("202[45]*/RaceLapData.json"))
             for item in read(path)["races"] if eligible_record(item)]
    if len(valid)!=len(set(valid)):
        raise ValueError("duplicate lap")
    t = style[style.index.isin(old) & style.index.isin(valid) & ~style.straight]
    n = t.groupby(KEY).size()
    n = n[n.ge(30)]
    if n.sum()!=expected:
        raise ValueError("training set changed")
    return n.index


def gate(style, dog_count, keys, model):
    if model["input"]!=PACE_INPUT:
        raise ValueError("unexpected clock model")
    f = style[style.day.dt.year.eq(2026)].copy()
    eligible = (f.sizeField.ge(8) & ~f.straight & dog_count.reindex(f.index).ge(3)
                & pd.MultiIndex.from_frame(f[KEY]).isin(keys))
    x = (f[PACE_INPUT].to_numpy(float)-np.array(model["mean"]))/np.array(model["scale"])
    prob = expit(model["beta"][0]+x@np.array(model["beta"][1:]))
    if not np.isfinite(prob).all():
        raise ValueError("invalid race score")
    return pd.DataFrame(dict(eligible=eligible,prob=prob,use=eligible & (prob>=model["threshold"])))


def route(part, flags):
    base = part[part.model.eq("baseline")].set_index("raceID").sort_index()
    pace = part[part.model.eq("pace")].set_index("raceID").sort_index()
    if not base.index.is_unique or not base.index.equals(pace.index):
        raise ValueError("missing counterpart")
    flag = flags.loc[base.index,"use"]
    choice = pd.concat([base[~flag],pace[flag]]).sort_index()
    choice["model"] = "pace"
    return pd.concat([base,choice]).reset_index()


def evaluate(v, scored, args):
    model = read(args.report/"models.json")
    pool = by_race(v)
    clean = v[v["単勝オッズ"].notna() & v["人気"].notna()]
    style = context(clean)
    keys = training_keys(args.laps,scored,style,model["clock"]["training"])
    flags = gate(style,clean.groupby("id").dog.sum(),keys,model["clock"])
    base = model["wide"]["baseline"]
    beta = np.array(model["wide"]["weights"])
    rows = []
    for field,rid,x,block in inputs(args,pool,26):
        rows.extend(cards(rid,str(field.day.date()),field,x,block[["a","b"]].to_numpy(),
                    block.hit.to_numpy(bool),base,beta))
    frame = pd.DataFrame(rows)
    path = args.artifact/"longshot_wide_coherent/verified_payout_pairs_2026.csv"
    if sha(path)!=PAYOUT_SHA:
        raise ValueError("dividends changed")
    hist = attach_payouts(frame,pd.read_csv(path,dtype={"raceID":str}))
    fresh = replay(args,v,pool,base,beta)
    original = pd.read_csv(args.report/"wide.csv")
    results,ledger = [],[]
    for name,part in [("history",frame),("payouts",hist),("saved",fresh)]:
        ref = original[original.group.eq(name)]
        for old,r in zip(ref.to_dict("records"),wide_summary(name,part),strict=True):
            for col in ["changed","races","baseHits","paceHits","baseBrier","paceBrier","payoutDelta"]:
                if col in r and not np.isclose(old[col],r[col],atol=1e-9):
                    raise ValueError("original mismatch "+col)
        combined = route(part,flags)
        idx = flags.loc[part.raceID.unique()]
        for row in wide_summary(name,combined):
            results.append(dict(**row,eligible=idx.eligible.sum(),activated=idx.use.sum()))
        if name!="history":
            a,b = [combined[combined.model.eq(m)].set_index("raceID") for m in ("baseline","pace")]
            ledger.append(idx.join(pd.DataFrame(dict(day=a.day,group=name,diff2=b.paid2-a.paid2,
                                                    diff3=b.paid3-a.paid3))))
    save(results,args.report/"gate.csv")
    pd.concat(ledger).to_csv(args.report/"gate_ledger.csv",index_label="raceID",float_format="%.8f")


if __name__=="__main__":
    args = options()
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=HISTORY_SHA:
        raise ValueError("history changed")
    _,_,entries = frozen_inputs(args)
    v = styles(prior_features(pd.read_parquet(args.history),entries))
    # Only historical race IDs are needed, no 2026 outcomes.
    from research_longshot_win_portfolio import race_features
    _,r = race_features(v[v["日付"].dt.year.between(2024,2025)].copy())
    evaluate(v,r[r.dogs.ge(3)].reset_index(),args)
