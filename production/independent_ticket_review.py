"""Frozen paper comparisons from 14 December 2026. Run --live for pre-race cards."""
import argparse
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import combinations, permutations
import json
from pathlib import Path

import all_bet_forward as win
import triple_forward as trio
from aligned_portfolio_review import pool_results, read
from all_bet_baseline import result_state
from research_triple_baseline import index_unique, load_rows
from formal_portfolio_capture import JST, digest, load, stamp, window
from win_odds_freshness import validate_win_odds_freshness

START = "2026-12-14"
RULES = ("win_rank3_s", "win_floor", "trio_hole_paid_s")
ERRORS = (ValueError, TypeError, KeyError, OSError, ArithmeticError, IndexError)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def code(numbers):
    return "".join(f"{i:02d}" for i in sorted(numbers))


def plans(horses, early):
    price = {h["number"]: Decimal(str(h["odds"])) for h in horses}
    weights = {h["number"]: Decimal(str(h["aiProbability"])) for h in horses}
    require(len(price) == len(horses) >= 5 and min(price.values()) >= 1
            and min(weights.values()) > 0, "invalid active horses")
    popular = sorted(price, key=lambda n: (price[n], n))
    rank = sorted(price, key=lambda n: (-weights[n], n))
    stable = set()
    for n in price:
        old = Decimal(str(early[code([n])]["low"]))
        require(old >= 1, "invalid earlier price")
        if 5 * abs(old - price[n]) < old:
            stable.add(n)
    top = [n for n in rank[:3] if n in stable]
    floor = [code([n]) for n in top if price[n] > len(top)]
    market_floor = [code([n]) for n in popular if n in stable and price[n] > len(top)]
    rank3 = rank[2] in stable
    pools = []
    if set(rank[:2]) <= stable:
        pools = [tuple(sorted((*pair, outsider))) for outsider in popular[5:]
                 if 10 <= price[outsider] <= 50 for pair in combinations(popular[:5], 2)]

    def trio_tickets(w):
        total = sum(w.values())
        def score(t):
            return sum((w[i] / total) * (w[j] / (total-w[i])) * (w[k] / (total-w[i]-w[j]))
                       for i, j, k in permutations(t))
        return [code(t) for t in sorted(pools, key=lambda t: (-score(t), t))[:3]]
    return {RULES[0]: ([code([rank[2]])], [code([popular[2]])]) if rank3 else ([], []),
            RULES[1]: (floor, market_floor[:len(floor)]),
            RULES[2]: (trio_tickets(weights), trio_tickets({n: 1/v for n,v in price.items()}))}


def inputs(root, day, rid, now, expected=None):
    bundle = load(root, day, rid)
    if expected is not None:
        require(bundle["fingerprint"] == expected, "audit fingerprint mismatch")
    p = bundle["prediction"]
    folder = root / "reports" / day.replace("-", "")
    w = win.validate(read(folder / "all_bet_v1/win" / (rid + ".json")))
    require(w["status"] == "ready" and w["prediction"] == p, "win archive mismatch")
    official = w["entryEvidence"]
    require(stamp(official["scheduledPostJST"]) == stamp(day+"T"+p["startTime"]),
            "official and recorded post times differ")
    decision = window(day, p["startTime"], bundle["recordedAtJST"])
    receipt = stamp(p["winOddsFreshness"]["receivedAtJST"])
    ev = p["winOddsFreshness"]
    require(ev["sourceRaceID"] == rid and ev["sourceRaceDateJST"] == folder.name
            and ev["sourceProvider"] == "jra_official_web"
            and receipt <= window(day, p["startTime"], p["capturedAtJST"]) <= decision <= now
            and window(day, p["startTime"], w["recordedAtJST"]) <= decision
            and stamp(w["officialDatetime"]) < stamp(ev["sourceUpdatedAtJST"]) <= receipt,
            "win source or capture clock mismatch")
    source = {**ev, "data": {"official_datetime": ev["sourceUpdatedAtJST"]}}
    validate_win_odds_freshness(source, decision)
    return p, w, source, plans(p["horses"], w["odds"])


def current_trio(root, p, now):
    day, rid = p["raceDate"], p["raceID"]
    raw = read(root / "reports" / day.replace("-", "") / "jra_trio_research" / (rid+".json"))
    s = raw["snapshot"]
    field = sorted(h["number"] for h in p["horses"])
    ev = s["freshnessEvidence"]
    require(raw["recordFingerprint"] == digest({k:v for k,v in raw.items() if k!="recordFingerprint"})
            and raw["version"] == "jra-trio-research-v1" and s["status"] == "verified_interim"
            and s["researchOnly"] is True and s["sourceRaceID"] == s["raceID"] == rid
            and s["sourceProvider"] == "jra_official_web" and s["sourceRaceDateJST"] == day.replace("-","")
            and s["horseNumbers"] == field and s["raceDate"] == day
            and stamp(s["scheduledPostJST"]) == stamp(day+"T"+p["startTime"])
            and window(day,p["startTime"],s["receivedAtJST"]) <= stamp(raw["recordedAtJST"]) <= now,
            "trio quote binding")
    validate_win_odds_freshness({**s, "sourceTimePrecision":"minute",
                                 "data":{"official_datetime":ev["sourceUpdatedAtJST"]}}, now)
    odds = {code(t["numbers"]): t["odds"] for t in s["triples"]}
    require(len(odds)==len(s["triples"])==s["tripleCount"]
            and set(odds)=={code(t) for t in combinations(field,3)}
            and all(1 <= v < float("inf") for v in odds.values()), "invalid trio quote table")
    return odds


def live(root, now):
    day = now.date().isoformat()
    cards = []
    for path in sorted((root/"reports"/now.strftime("%Y%m%d")/"portfolio_live10").glob("*.json")):
        if day < START:
            continue
        try:
            p,w,source,choices = inputs(root, day, path.stem, now)
            if now >= stamp(day+"T"+p["startTime"])-timedelta(minutes=2):
                continue
            validate_win_odds_freshness(source, now)
            try:
                tri_prices = current_trio(root, p, now)
            except ERRORS:
                tri_prices = {}
            win_prices = {code([h["number"]]):h["odds"] for h in p["horses"]}
            for rule,(ids,_) in choices.items():
                prices = tri_prices if rule==RULES[2] else win_prices
                cards.append(dict(raceID=path.stem,rule=rule,ids=ids,
                                  status="skip" if not ids else "paper_candidate" if prices else "price_unverified",
                                  odds={i:prices[i] for i in ids if i in prices}))
        except ERRORS as exc:
            cards.append(dict(raceID=path.stem,status="hold",reason=str(exc)))
    return dict(paperOnly=True, asOfJST=now.isoformat(), cards=cards)


def settled_rows(root, row, now):
    day, rid = row["raceDate"], row["raceID"]
    p,w,_,choices = inputs(root, day, rid, now, row["inputFingerprint"])
    folder = root / "reports" / day.replace("-","")
    results = load_rows(folder/"ResultData.json")
    require(all(r["raceDate"]==day for r in results), "result cache day mismatch")
    actual = index_unique(results).get((day,rid))
    require(actual is not None and stamp(actual["resultUpdatedAtJST"]) <= now, "result unavailable at audit")
    state, finish = result_state(p, actual)
    require(state == row["resultState"] == "matched", "result binding mismatch")
    records = []
    for rule,(ids,control) in choices.items():
        item = dict(rule=rule, raceDate=day, raceID=rid, ids=ids, control=control)
        if not ids:
            records.append(dict(item, status="skip"))
            continue
        try:
            kind = "trio" if rule==RULES[2] else "win"
            source = trio.validate(read(folder/"triple_v1/trio"/(rid+".json"))) if kind=="trio" else w
            require(source["prediction"]==p and source["status"]=="ready", "pool archive mismatch")
            receipt = pool_results(root,p,source,kind,finish,now)
            require(receipt is not None, "payout unavailable")
            records.append(dict(item, status="settled", stake=100*len(ids),
                                pay=sum(receipt.get(i,0) for i in ids),
                                marketPay=sum(receipt.get(i,0) for i in control)))
        except ERRORS as exc:
            records.append(dict(item, status="hold",reason=str(exc)))
    return records


def summary(rows):
    used = [r for r in rows if r["status"]=="settled"]
    def roi(items):
        cost = sum(r["stake"] for r in items)
        return round(100*sum(r["pay"] for r in items)/cost,2) if cost else None
    ordered = sorted(used,key=lambda r:(-r["pay"],r["raceDate"],r["raceID"]))
    return dict(states=dict(Counter(r["status"] for r in rows)), entries=len(used),
                stake=sum(r["stake"] for r in used), pay=sum(r["pay"] for r in used),
                marketPay=sum(r["marketPay"] for r in used), hits=sum(r["pay"]>0 for r in used),
                marketHits=sum(r["marketPay"]>0 for r in used),
                different=sum(set(r["ids"])!=set(r["control"]) for r in used),
                roi=roi(ordered), roiWithoutLargest=roi(ordered[1:]), roiWithoutLargestTwo=roi(ordered[2:]))


def review(root, audit, start=START):
    require(audit["projectionState"]=="verified" and audit["aligned"]["countsAreCurrent"] is True
            and not audit.get("cohortLockRecoveryRequired"), "unverified aligned audit")
    now = stamp(audit["generatedAtJST"])
    rows, exceptions = [], []
    seen = set()
    for row in audit["races"]:
        day,rid = row["raceDate"],row["raceID"]
        if day < start:
            continue
        require((day,rid) not in seen,"duplicate race")
        seen.add((day,rid))
        if row["resultState"]!="matched":
            exceptions.append(dict(raceDate=day,raceID=rid,reason=row["resultState"]))
            continue
        try:
            rows.extend(settled_rows(root,row,now))
        except ERRORS as exc:
            exceptions.append(dict(raceDate=day,raceID=rid,reason=str(exc)))
    return dict(paperOnly=True,start=start,sourceAuditJST=audit["generatedAtJST"],observed=len(seen),
                evaluated=len({r["raceID"] for r in rows}), exceptions=exceptions,
                totals={rule:summary([r for r in rows if r["rule"]==rule]) for rule in RULES}, races=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    result = live(root,datetime.now(JST)) if args.live else review(root,read(root/"AlignedPortfolioReview.json"))
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
