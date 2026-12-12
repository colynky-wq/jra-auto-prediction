"""Supplement the final-odds race comparisons using later dated T-10 snapshots."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import formal_portfolio_capture as capture
from aligned_portfolio_review import read
from evaluate_longshot_top3_v2 import verified_fresh_win_odds
from inspect_frozen_win_probabilities import official_podium


def collect(book):
    audit = read(book/"AlignedPortfolioReview.json")
    if (audit["projectionState"] != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("verified audit required")
    excluded = {(r["raceDate"], r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    rows = []
    for row in audit["races"]:
        day, rid = row["raceDate"], row["raceID"]
        if not "2026-11-28" < day <= "2026-12-06" or row["resultState"] != "matched" or (day,rid) in excluded:
            continue
        frozen = capture.load(book,day,rid)
        race = frozen["prediction"]
        if frozen["fingerprint"] != row["inputFingerprint"]:
            raise ValueError("mismatched recording")
        if not verified_fresh_win_odds(race)[0] or not race["course"].startswith(("芝","ダ")) or "障" in race["raceName"]:
            continue
        h = pd.DataFrame(race["horses"])
        if (not np.isfinite(h[["odds","popularity"]]).all().all() or h.number.duplicated().any()
                or h.odds.min()<1 or h.popularity.min()!=1):
            raise ValueError("invalid frozen field")
        winner = official_podium(row["actualFinish"],h.number.tolist(),1,rid)
        if not winner:
            raise ValueError("missing winner")
        longshot = h.popularity.ge(6) & h.odds.ge(10)
        rows.append(dict(day=day,raceID=rid,field=len(h),favouriteOdds=h.odds.min(),
                         outsiders=int(longshot.sum()),longshotWon=int(h.loc[longshot,"number"].isin(winner).any())))
    frame = pd.DataFrame(rows)
    if frame.empty or frame.raceID.duplicated().any():
        raise ValueError("invalid later panel")
    return frame.sort_values(["day","raceID"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    collect(args.book).to_csv(args.output,index=False)
