"""Attribute paired Wide returns and describe fixed one/two/three-ticket variants."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


KEYS = ["date", "raceID", "a", "b"]
MODELS = ("market", "coherentV2")


def validate(frame, *, allow_missing_payout=False):
    required = set(KEYS + ["model", "policy", "ticket", "pairProbability",
                           "probabilityAnyHit", "hit", "payout"])
    if not required <= set(frame.columns) or frame.empty:
        raise ValueError("complete ticket evidence required")
    if frame[KEYS + ["model", "policy", "ticket"]].isna().any().any():
        raise ValueError("missing identity")
    if frame.duplicated(["raceID", "model", "policy", "a", "b"]).any():
        raise ValueError("duplicate pair")
    if not frame.a.lt(frame.b).all() or frame.groupby("raceID").date.nunique().ne(1).any():
        raise ValueError("unordered pair or ambiguous race day")
    if not frame.hit.map(lambda x: isinstance(x, (bool, np.bool_))).all():
        raise ValueError("boolean hit evidence required")
    for col in ("pairProbability", "probabilityAnyHit"):
        if not np.isfinite(frame[col]).all():
            raise ValueError("unsettled or invalid values")
    known = frame.loc[frame.payout.notna()] if allow_missing_payout else frame
    if not np.isfinite(known.payout).all():
        raise ValueError("unsettled or invalid values")
    if (known.payout.lt(0).any() or known.payout.mod(1).ne(0).any()
            or not known.hit.eq(known.payout.gt(0)).all()):
        raise ValueError("payout / hit mismatch")
    for col in ("pairProbability", "probabilityAnyHit"):
        if not frame[col].between(0, 1).all():
            raise ValueError("invalid probability")
    if set(frame.model) != set(MODELS) or set(frame.policy) != {"pairRank", "maximumAnyHit"}:
        raise ValueError("unexpected fixed candidates")
    if set(zip(frame.model, frame.policy)) != {(m, p) for m in MODELS for p in ("pairRank", "maximumAnyHit")}:
        raise ValueError("identical races with all four candidates required")
    support = set(frame.raceID)
    for _, g in frame.groupby(["model", "policy"]):
        grouped = g.groupby("raceID")
        if set(g.raceID) != support or not grouped.size().eq(3).all():
            raise ValueError("identical races with exactly three tickets required")
        if not grouped.ticket.apply(lambda x: sorted(x.tolist()) == [1, 2, 3]).all():
            raise ValueError("duplicate or missing ticket rank")
        if not grouped.probabilityAnyHit.nunique().eq(1).all():
            raise ValueError("portfolio chance differs within a race")
    reference = frame.groupby(KEYS).agg(n=("payout", "nunique"), h=("hit", "nunique"))
    if (reference.n.gt(1).any() or reference.h.ne(1).any()
            or (not allow_missing_payout and reference.n.ne(1).any())):
        raise ValueError("same ticket has inconsistent outcome")


def variant(part, count):
    selected = part.loc[part.ticket <= count]
    races = selected.groupby(["date", "raceID"]).agg(
        payout=("payout", "sum"), hit=("hit", "max"))
    stake = 100 * count
    daily = races.groupby(level="date").payout.agg(["sum", "count"])
    leave = []
    for day, row in daily.iterrows():
        spent = stake * (len(races) - int(row["count"]))
        leave.append(dict(omittedDay=day, remainingRaces=len(races)-int(row["count"]),
                          returnPct=100*(float(races.payout.sum())-float(row["sum"]))/spent
                          if spent else None))
    return dict(races=len(races), days=len(daily), tickets=len(selected), ticketsPerRace=count,
                stakeYen=stake*len(races), payoutYen=int(races.payout.sum()),
                profitYen=int(races.payout.sum())-stake*len(races),
                returnPct=100*float(races.payout.sum())/(stake*len(races)),
                hitRaces=int(races.hit.sum()), profitableRaces=int(races.payout.gt(stake).sum()),
                torigamiRaces=int((races.payout.gt(0)&races.payout.lt(stake)).sum()),
                selectedPairBrier=float(np.mean((selected.pairProbability-selected.hit.astype(int))**2)),
                meanSelectedPairProbability=float(selected.pairProbability.mean()),
                observedSelectedPairHitRate=float(selected.hit.mean()),
                leaveOneDayOut=leave)


def analyze(frame):
    validate(frame)
    ranked = frame.loc[frame.policy.eq("pairRank")]
    left = ranked.loc[ranked.model.eq("market")]
    right = ranked.loc[ranked.model.eq("coherentV2")]
    merged = left.merge(right, on=KEYS, how="outer", indicator=True, validate="one_to_one",
                        suffixes=("_market", "_ai"))
    merged["payout"] = merged.payout_market.fillna(merged.payout_ai)
    bins = {}
    for kind, g in merged.groupby("_merge", observed=True):
        bins[str(kind)] = dict(tickets=len(g), hitTickets=int(g.payout.gt(0).sum()),
                               payoutYen=int(g.payout.sum()))
    common = merged.loc[merged._merge.eq("both")].groupby("raceID").size()
    overlap = common.reindex(left.raceID.unique(), fill_value=0).value_counts().sort_index()
    daily = ranked.groupby(["date", "model"]).payout.sum().unstack()
    per_race = ranked.groupby(["raceID", "model"]).payout.sum().unstack()
    difference = per_race.coherentV2 - per_race.market
    attribution = dict(
        commonTickets=bins.get("both", dict(tickets=0, hitTickets=0, payoutYen=0)),
        marketOnly=bins.get("left_only", dict(tickets=0, hitTickets=0, payoutYen=0)),
        aiOnly=bins.get("right_only", dict(tickets=0, hitTickets=0, payoutYen=0)),
        commonTicketCountByRace={str(k):int(v) for k,v in overlap.items()},
        aiPaysMoreRaces=int(difference.gt(0).sum()),
        equalPayoutRaces=int(difference.eq(0).sum()),
        aiPaysLessRaces=int(difference.lt(0).sum()),
        payoutDifferenceYen=int(difference.sum()),
        perDay=[dict(day=day, marketPayoutYen=int(row.market), aiPayoutYen=int(row.coherentV2),
                     differenceYen=int(row.coherentV2-row.market)) for day,row in daily.iterrows()],
    )
    variants = []
    for (model, policy), g in frame.groupby(["model", "policy"]):
        counts = (1, 2, 3) if policy == "pairRank" else (3,)
        for count in counts:
            variants.append(dict(model=model, policy=policy, **variant(g, count)))
    return dict(version="wide-return-attribution-v1", researchOnly=True,
                races=frame.raceID.nunique(), days=frame.date.nunique(),
                attribution=attribution, fixedVariants=variants,
                interpretation=[
                    "Ticket selections in this archive were computed retrospectively on frozen T-10 inputs.",
                    "Variants are descriptive comparisons using fixed prefixes of the original ranking.",
                    "Prices available at the decision are absent from this input; no price or EV threshold is selected.",
                    "Do not fit calibration or choose the most profitable variant using these evaluation outcomes.",
                    "Profit uncertainty depends on independent race days; four days do not establish a stable advantage."
                ])


def analyze_available_settlements(frame):
    """Validate the whole input, then compare only fully settled shared races.

    Missing payouts are preserved in the original archive, never imputed.
    Invalid identities, probabilities and conflicting known outcomes remain errors,
    including in races which are not yet eligible for return attribution.
    """
    validate(frame, allow_missing_payout=True)
    complete = frame.groupby("raceID").payout.transform(lambda p: p.notna().all())
    settled = frame.loc[complete].copy()
    excluded = frame.loc[~complete]
    coverage = {
        "inputRaces": int(frame.raceID.nunique()),
        "settledRaces": int(settled.raceID.nunique()),
        "incompletePayoutRaces": int(excluded.raceID.nunique()),
        "incompletePayoutRaceIDs": sorted(excluded.raceID.unique().tolist()),
        "missingPayoutTickets": int(frame.payout.isna().sum()),
        "excludedTickets": len(excluded),
        "policy": "all four fixed candidates fully settled on identical races",
    }
    if settled.empty:
        return dict(version="wide-return-attribution-v1", researchOnly=True,
                    status="awaiting_complete_payout", races=0, days=0,
                    settlementCoverage=coverage, attribution=None, fixedVariants=[],
                    interpretation=["No fully settled shared race; return metrics unavailable."])
    result = analyze(settled)
    result.update(status="settled_subset", settlementCoverage=coverage)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tickets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = pd.read_csv(args.tickets, dtype={"raceID":str, "date":str})
    result = analyze_available_settlements(data)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+"\n")
    concise = {k:v for k,v in result.items() if k not in ("interpretation", "fixedVariants")}
    concise["fixedVariants"] = [{k:v for k,v in row.items() if k != "leaveOneDayOut"}
                               for row in result["fixedVariants"]]
    print("WIDE_RETURN_ATTRIBUTION", json.dumps(concise, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
