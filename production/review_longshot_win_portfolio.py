"""Replay the pre-race AI and market order, with published win payouts."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

import formal_portfolio_capture as capture
from aligned_portfolio_review import read
from evaluate_longshot_top3_v2 import verified_fresh_win_odds
from inspect_frozen_win_probabilities import official_podium
from jra_wide_pilot import CAPTURE_NAME, validate_capture
from research_longshot_win_portfolio import (
    HISTORY_SHA, cards, prior_features, probability_models, race_features, rank_dogs, summary,
)


def audited(book):
    audit = read(book/"AlignedPortfolioReview.json")
    if (audit["projectionState"] != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("verified projection required")
    excluded = {(r["raceDate"],r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    for row in audit["races"]:
        day,rid = row["raceDate"],row["raceID"]
        if not "2026-11-28" < day <= "2026-12-06" or row["resultState"] != "matched" or (day,rid) in excluded:
            continue
        raw = capture.load(book,day,rid)
        if raw["fingerprint"] != row["inputFingerprint"]:
            raise ValueError("mismatched capture")
        race = raw["prediction"]
        if not race["course"].startswith(("芝","ダ")) or "障" in race["raceName"]:
            continue
        numbers = [h["number"] for h in race["horses"]]
        winner, = official_podium(row["actualFinish"],numbers,1,rid)
        yield race,winner


def published(roots,receipts):
    # These results are independent of the result ingestion on the production branch.
    proof = {r["raceID"]:r for r in read(receipts)}
    for root in roots:
        for path in sorted((root/"reports/20261212/jra_wide_pilot").glob("*/"+CAPTURE_NAME)):
            race = validate_capture(read(path),"2026-12-12")["prediction"]
            rid = race["raceID"]
            receipt = proof.pop(rid)
            roster = {str(h["number"]):h["name"] for h in race["horses"]}
            encoded = json.dumps(roster,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
            if path.parent.name!=rid or hashlib.sha256(encoded).hexdigest()!=receipt["rosterSha256"]:
                raise ValueError("roster mismatch")
            winner, = [n for rank,n in receipt["podium"] if rank==1]
            yield race,winner
    if proof:
        raise ValueError("missing pilot inputs")


def frozen_inputs(args):
    payouts = {p["raceID"]:p for p in read(args.output/"win_payments.json")}
    races, runners, entries = {}, [], []
    inputs = list(audited(args.book))+list(published(args.pilot,args.receipts))
    for race,winner in inputs:
        rid = race["raceID"]
        if not verified_fresh_win_odds(race)[0]:
            continue
        h = pd.DataFrame(race["horses"])
        if (rid in races or h.number.duplicated().any() or winner not in set(h.number)
                or not np.isfinite(h[["popularity","odds","aiProbability"]]).all().all()
                or h.odds.min()<1 or h.popularity.min()!=1):
            raise ValueError("invalid field")
        entries.append(pd.DataFrame({
            "日付":pd.Timestamp(race["raceDate"]), "レースID":rid, "馬番":h.number,
            "馬キー":h.horseKey, "芝ダ":race["course"][0], "距離":int(race["course"][1:-1]),
            "人気":h.popularity, "単勝オッズ":h.odds, "頭数":len(h), "障害":False,
            "着順":np.nan, "初角":np.nan,
        }))
        group = h[h.popularity.ge(6) & h.odds.ge(10)].copy()
        group["id"] = rid
        group["market"] = 1/group.odds
        group["ai"] = group.aiProbability/100
        group["yen"] = 0
        if winner in set(group.number):
            receipt = payouts.pop(rid)
            if receipt["winner"]!=winner or receipt["yen"]<=0 or receipt["yen"]%10:
                raise ValueError("winner mismatch")
            group.loc[group.number.eq(winner),"yen"] = receipt["yen"]
        races[rid] = dict(day=race["raceDate"],dogs=len(group),winner=winner)
        runners.append(group)
    if payouts or len(races)!=79:
        raise ValueError("unexpected pre-race sample")
    return (pd.concat(runners,ignore_index=True),pd.DataFrame.from_dict(races,orient="index"),
            pd.concat(entries,ignore_index=True))


def review(args):
    actual,races,entries = frozen_inputs(args)
    frame = cards(actual,races)
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=HISTORY_SHA:
        raise ValueError("history mismatch")
    history = pd.read_parquet(args.history)
    horses,r = race_features(prior_features(history,entries))
    probability_models(horses,r)
    d = rank_dogs(horses,r)
    later = d[d.id.isin(frame.index)].drop(columns="yen")
    settled = later.merge(actual[["id","number","yen"]],on=["id","number"],validate="one_to_one")
    if len(settled)!=frame.dogs.sum() or set(settled.id)!=set(frame.index):
        raise ValueError("replay and saved AI cohorts disagree")
    replay = cards(settled,r.loc[frame.index])
    if not frame.filter(regex="market").equals(replay.filter(regex="market")):
        raise ValueError("market baseline differs")
    for col in replay.filter(regex="model").columns:
        frame[col.replace("model","replay")] = replay[col]
    frame["highResidual"] = replay.high
    frame["predictedPositive"] = replay.positive
    detail = frame.drop(columns=["ev1","ev2","ev3","positive"]).sort_index()
    detail.to_csv(args.output/"prerace_tickets.csv",index_label="raceID")
    rows = []
    for period,panel in (("Nov30-Dec06",frame[frame.day.lt("2026-12-12")]),
                         ("Dec12",frame[frame.day.eq("2026-12-12")]),("combined",frame)):
        rows.extend(summary(panel,period,"all"))
    for rule,panel in (("all",replay),("high",replay[replay.high]),("positive",replay[replay.positive])):
        rows.extend(summary(panel,"replay",rule))
    pd.DataFrame(rows).to_csv(args.output/"prerace.csv",index=False,float_format="%.5f")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book","receipts","output","history"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    review(parser.parse_args())
