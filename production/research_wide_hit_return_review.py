"""Matched Wide outcomes from immutable pilot records, with explicit replay cohorts."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path

from jra_wide_pilot import (CAPTURE_NAME, SHADOW, JST, frozen_models, hit_return_cards,
                            prices, read, settle, validate_capture, validate_shadow)
from longshot_top3_v2_runtime import path_for
from research_longshot_wide_odds_replay import frozen_coherent_field
from train_longshot_top3 import odds_underdog
from aligned_portfolio_review import wide_results
from all_bet_baseline import result_state
from build_bet_research_data import checked_results
from jra_wide_pilot import evaluate_tickets


def summarize(rows):
    selected = [r for r in rows if r["state"] == "selected"]
    settled = [r for r in selected if "paid" in r]
    result = dict(records=len(rows), selected=len(selected), skipped=len(rows)-len(selected),
                  changed=sum(r["changed"] for r in selected), settled=len(settled),
                  pending=len(selected)-len(settled))
    for side in ("baseline", "challenger"):
        total = sum(r["paid"][side]["stakeYen"] for r in settled)
        payout = sum(r["paid"][side]["payoutYen"] for r in settled)
        hits = sum(r["paid"][side]["hits"] > 0 for r in settled)
        result[side] = dict(
            predictedHitPct=100*sum(r[side]["probabilityAnyHit"] for r in selected)/len(selected) if selected else None,
            predictedReturnPct=sum(r[side]["expectedLowerReturnPct"] for r in selected)/len(selected) if selected else None,
            settledStakeYen=total, settledPayoutYen=payout if settled else None,
            hitRaces=hits if settled else None, hitPct=100*hits/len(settled) if settled else None,
            returnPct=100*payout/total if total else None,
            profitableRaces=sum(r["paid"][side]["payoutYen"] > r["paid"][side]["stakeYen"]
                                for r in settled) if settled else None)
    return result


def review(root, day8, now):
    day = datetime.strptime(day8, "%Y%m%d").date().isoformat()
    folder = root/"reports"/day8
    rows, counts, seen = [], Counter(), set()
    paths = sorted((folder/"jra_wide_pilot").glob("*/"+CAPTURE_NAME))
    for path in paths:
        record = validate_capture(read(path), day)
        race = record["prediction"]
        rid = race["raceID"]
        if rid in seen or path.parent.name != rid:
            raise ValueError("ambiguous pilot path")
        seen.add(rid)
        counts[record["quoteStatus"]] += 1
        if record["officialWide"] is None:
            continue
        saved = read(path_for(root, day, rid))
        if saved["recordFingerprint"] != record["longshotFingerprint"]:
            raise ValueError("original model inputs differ")
        horses = sorted(race["horses"], key=lambda h:h["number"])
        short = odds_underdog([h["popularity"] for h in horses], [h["odds"] for h in horses])
        field, numbers = frozen_coherent_field(race, horses, short, saved)
        quotes = prices(record["officialWide"])
        if set(quotes) != set(map(tuple, numbers)):
            raise ValueError("incomplete official prices")
        cohort = "preRace" if SHADOW in record else "replay"
        if cohort == "preRace":
            plans = record[SHADOW]
        else:
            plans = hit_return_cards(field, numbers, frozen_models()["coherentV2"], quotes)
            validate_shadow(plans, record["oddsFilteredCards"], quotes)
        paid = {}
        state = "awaiting_results"
        if (folder/"ResultData.json").exists():
            if cohort == "preRace":
                receipt = settle(root, day8, now, race_id=rid)
                state = receipt["state"]
                if state == "settled":
                    paid = receipt[SHADOW]
            else:
                actual = checked_results(folder/"ResultData.json", day, now).get((day,rid))
                state, finish = result_state(race, actual)
                if state == "matched":
                    payouts = wide_results(root, race, finish)
                    state = "settled" if payouts else "awaitingPayout"
                    if payouts:
                        for k, card in plans["cards"].items():
                            if card["state"] == "selected":
                                paid[k] = {s:evaluate_tickets([dict(a=a,b=b) for a,b in card[s]["pairs"]], payouts)
                                           for s in ("baseline","challenger")}
        for k, card in plans["cards"].items():
            row = dict(cohort=cohort, raceID=rid, count=k, state=card["state"],
                       captureFingerprint=record["fingerprint"], ageSeconds=record["quoteAgeSeconds"],
                       resultState=state)
            if card["state"] == "selected":
                row["changed"] = card["baseline"]["pairs"] != card["challenger"]["pairs"]
                for side in ("baseline", "challenger"):
                    row[side] = {metric:card[side][metric] for metric in ("probabilityAnyHit","expectedLowerReturnPct")}
                if k in paid:
                    row["paid"] = {side:paid[k][side] for side in ("baseline", "challenger")}
            rows.append(row)
    return dict(day=day, researchOnly=True, pilotRecords=len(paths), quoteStatus=dict(counts),
                summary={c:{k:summarize([r for r in rows if r["cohort"]==c and r["count"]==k])
                            for k in ("2","3")} for c in ("preRace","replay")}, rows=rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--day",required=True)
    p.add_argument("--output",type=Path,required=True)
    args = p.parse_args()
    report = review(args.root,args.day,datetime.now(JST))
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print(json.dumps(report["summary"]["replay"]))
