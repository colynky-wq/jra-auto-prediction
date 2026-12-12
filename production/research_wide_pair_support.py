"""Replay a fixed two-ticket Wide entry rule using archived odds and settlements."""
import argparse
import ast
import hashlib
from itertools import combinations
import json
from pathlib import Path

import numpy as np
import pandas as pd

import formal_portfolio_capture as capture
from aligned_portfolio_review import read, wide_results
from inspect_frozen_win_probabilities import official_podium
from jra_wide_pilot import CAPTURE_NAME, frozen_models, validate_capture
from longshot_top3_v2_runtime import path_for
from research_longshot_wide_coherent import outcome_probabilities, pair_marginals, probability_of_any
from research_longshot_wide_odds_replay import frozen_coherent_field
from train_longshot_top3 import odds_underdog


def checked_csv(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"unexpected input {path}")
    return pd.read_csv(path, dtype={"raceID": str})


def score(day, rid, chance, pairs, ratios, paid, ref=None):
    mean = float(np.mean(ratios))
    previous = chance >= 0.1804669269430734 and mean >= 1.0582034461484033
    if (len(set(pairs)) != 2 or not 0 < chance <= 1 or not np.isfinite(ratios).all()
            or min(ratios) <= 0 or paid < 0 or int(paid) != paid):
        raise ValueError(f"invalid tickets {rid}")
    if ref is not None and (not np.allclose([chance, mean], [ref.chance, ref.relative], atol=1e-10, rtol=0)
                            or ref.both != previous or ref.paid != paid or ref.day != day):
        raise ValueError(f"reference disagrees {rid}")
    return dict(day=day, raceID=rid, tickets=str(pairs), chance=chance, ratio1=ratios[0],
                ratio2=ratios[1], previous=previous, proposed=previous and min(ratios) >= 1,
                paid=int(paid))


def historical(artifact, reference):
    selections = checked_csv(artifact/"longshot_wide_portfolio_selection/portfolio_verified_payouts_2026.csv",
                             "e9643d141f080c6f428ff6c8a95ad6d2dd3d133b4588e7694457eaa6bf374026")
    market = checked_csv(artifact/"longshot_wide_coherent/verified_payout_pairs_2026.csv",
                         "6ec81710c38f9be307232121099ea69221f798add367fe0515abd35dcb29d4c2")
    ranked = selections.query("model=='coherentV2' and policy=='pairRank' and ticket<=2")
    selected = ranked[ranked.raceID.isin(reference.index)]
    rows = selected.merge(market, on=["raceID","date","a","b"], validate="one_to_one")
    if (len(rows) != 2*len(reference) or not rows.payout_x.eq(rows.payout_y).all()
            or not rows.hit_x.eq(rows.payout_x.gt(0)).all()
            or not np.allclose(rows.pairProbability, rows.coherentV2, atol=1e-10, rtol=0)):
        raise ValueError("historical ticket mismatch")
    output = []
    for rid, group in rows.sort_values("ticket").groupby("raceID"):
        ref = reference.loc[rid]
        pairs = list(zip(group.a, group.b))
        output.append(score(group.date.iloc[0], rid, ref.chance, pairs,
                            (group.coherentV2/group.market).tolist(), group.payout_x.sum(), ref))
    return output


def forecast(race, saved, model):
    horses = sorted(race["horses"], key=lambda h: h["number"])
    outsiders = odds_underdog([h["popularity"] for h in horses], [h["odds"] for h in horses])
    field, numbers = frozen_coherent_field(race, horses, outsiders, saved)
    outcomes = outcome_probabilities(field, model)
    q = pair_marginals(field, outcomes)
    market = pair_marginals(field, outcome_probabilities(field, {"spec":"market"}))
    pool = field.candidate_edges
    choice = pool[np.argsort(-q[pool], kind="stable")[:2]]
    return (list(map(tuple, numbers[choice].tolist())), q[choice]/market[choice],
            probability_of_any(field.edges, outcomes, choice))


def t10(book, snapshots, reference, model):
    audit = read(book/"AlignedPortfolioReview.json")
    if (audit["projectionState"] != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("verified audit required")
    excluded = {(r["raceDate"],r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    records = {(r["raceDate"],r["raceID"]):r for r in audit["races"] if r["resultState"] == "matched"}
    output = []
    for rid, ref in reference.iterrows():
        day = ref.day
        raw = capture.load(book, day, rid)
        row = records[day,rid]
        if (day,rid) in excluded or row["inputFingerprint"] != raw["fingerprint"]:
            raise ValueError("ineligible input")
        race = raw["prediction"]
        pairs, ratios, chance = forecast(race, read(path_for(snapshots, day, rid)), model)
        if pairs != ast.literal_eval(ref.tickets):
            raise ValueError("frozen ticket order differs")
        podium = official_podium(row["actualFinish"], [h["number"] for h in race["horses"]], 3, rid)
        amounts = wide_results(book, race, podium)
        paid = sum(amounts[f"{a:02d}{b:02d}"][1] for a,b in pairs)
        output.append(score(day, rid, chance, pairs, ratios, paid, ref))
    return output


def december(roots, payments, model):
    day = "2026-12-12"
    receipts = {r["raceID"]:r for r in payments}
    output = []
    seen = set()
    for root in roots:
        for path in sorted((root/"reports/20261212/jra_wide_pilot").glob("*/"+CAPTURE_NAME)):
            record = validate_capture(read(path), day)
            race = record["prediction"]
            rid = path.parent.name
            if rid in seen or rid != race["raceID"]:
                raise ValueError("duplicate or incorrect race")
            seen.add(rid)
            saved = read(path_for(root, day, rid))
            if saved["recordFingerprint"] != record["longshotFingerprint"]:
                raise ValueError("incorrect model input")
            pairs, ratios, chance = forecast(race, saved, model)
            sealed = record["probabilityCards"]["coherentV2/pairRank"]["tickets"][:2]
            if pairs != [(p["a"],p["b"]) for p in sealed]:
                raise ValueError("ticket mismatch")
            receipt = receipts[rid]
            roster = {str(h["number"]):h["name"] for h in race["horses"]}
            raw = json.dumps(roster,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
            podium = receipt["podium"]
            winning = {tuple(sorted((a,b))) for (ra,a),(rb,b) in combinations(podium,2) if not ra==rb==3}
            payouts = {(a,b):v for a,b,v in receipt["pairs"]}
            if (hashlib.sha256(raw).hexdigest() != receipt["rosterSha256"]
                    or receipt["url"] != "https://race.sp.netkeiba.com/?pid=race_result&race_id="+rid
                    or sorted(r for r,_ in podium) not in ([1,2,3],[1,2,3,3])
                    or winning != set(payouts) or len(payouts) != len(receipt["pairs"])
                    or any(v<=0 or v%10 for v in payouts.values())):
                raise ValueError("result mismatch")
            output.append(score(day, rid, chance, pairs, ratios, sum(payouts.get(p,0) for p in pairs)))
    if seen != set(receipts) or len(receipts) != len(payments):
        raise ValueError("payment panel differs")
    return output


def summary(frame):
    result = {}
    for label, group in (("all", frame), ("previous", frame[frame.previous]),
                         ("proposed", frame[frame.proposed]), ("removed", frame[frame.previous & ~frame.proposed])):
        n = len(group)
        hits = int(group.paid.gt(0).sum())
        paid = int(group.paid.sum())
        result[label] = dict(entered=n,hits=hits,days=group.day.nunique(),stake=200*n,paid=paid,
                             net=paid-200*n,hitPct=100*hits/n if n else None,
                             returnPct=paid/(2*n) if n else None)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("artifact","reference","book","snapshots","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--pilot",nargs="+",type=Path,required=True)
    args = parser.parse_args()
    reference = [checked_csv(args.reference/(key+".csv"), sha).query("k==2").set_index("raceID",verify_integrity=True)
                 for key,sha in (("history","4538c6b9dead06030fd1de8bf410023cc347e24a85fd0eec9119af7ff9dce623"),
                                 ("t10","a457571f5d59500f2f8f84220411f03ac995a2c6163e7f518adf6c75d82dfaeb"))]
    model = frozen_models()["coherentV2"]
    panels = {"history":historical(args.artifact, reference[0]),
              "t10":t10(args.book, args.snapshots, reference[1], model),
              "dec12":december(args.pilot, read(args.output/"payments.json"), model)}
    frames = {key:pd.DataFrame(rows).sort_values("raceID").assign(panel=key) for key,rows in panels.items()}
    total = pd.concat(frames.values(), ignore_index=True)
    if total.raceID.duplicated().any() or [len(f) for f in frames.values()] != [314,80,19]:
        raise ValueError("unexpected cohort overlap or size")
    total.to_csv(args.output/"races.csv",index=False,float_format="%.12f")
    report = {key:summary(f) for key,f in frames.items()}
    (args.output/"report.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print(json.dumps(report,indent=2))
