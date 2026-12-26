"""Frozen virtual experiment. Probabilities are fractions, prices are gross multiples."""
from collections import defaultdict
from datetime import datetime
from itertools import combinations
from math import isfinite, sqrt


def distribution(weights):
    if len(weights) < 3 or not all(isfinite(w) and w > 0 for w in weights.values()):
        raise ValueError("invalid field or probability")
    total = sum(weights.values())
    second = {n: w ** .85 for n, w in weights.items()}
    third = {n: w ** .72 for n, w in weights.items()}
    for i in weights:
        others = weights.keys() - {i}
        denom = sum(second[j] for j in others)
        for j in others:
            rest = others - {j}
            scale = weights[i] / total * second[j] / denom / sum(third[k] for k in rest)
            for k in rest:
                yield (i, j, k), scale * third[k]


def evaluate(weights, favorite, prices):
    top = {n: [0., 0., 0.] for n in weights}
    joint = dict.fromkeys(weights, 0.)
    wide = defaultdict(float)
    triples = defaultdict(float)
    for order, p in distribution(weights):
        for rank, n in enumerate(order):
            for limit in range(rank, 3):
                top[n][limit] += p
            if favorite not in order:
                joint[n] += p
        triple = tuple(sorted(order))
        triples[triple] += p
        for pair in combinations(triple, 2):
            wide[pair] += p
    if prices.keys() != wide.keys():
        raise ValueError("wide coverage")
    ranked = sorted(wide, key=lambda t: (-wide[t] * prices[t], t))
    picks = [t for t in ranked if wide[t] >= .05 and wide[t] * prices[t] >= 1.10][:3]
    risk = dict(profit=0., even=0., torigami=0., miss=0.)
    if picks:
        for triple, p in triples.items():
            payout = sum(round(100 * prices[t]) for t in picks if set(t) <= set(triple))
            net = payout - 100 * len(picks)
            risk["miss" if not payout else "profit" if net > 0 else "even" if not net else "torigami"] += p
    return dict(top=top, favoriteOutAndTop3=joint,
                wide={f"{a:02}{b:02}": wide[a,b] for a,b in sorted(wide)},
                virtualWide=[f"{a:02}{b:02}" for a,b in picks],
                quotedRisk=risk if picks else None)


def forecast(horses, pairs):
    odds = {h["number"]: h["odds"] for h in horses}
    if len(odds) != len(horses) or not all(isfinite(o) and o >= 1 for o in odds.values()):
        raise ValueError("invalid win odds")
    prices = {}
    for pair in pairs:
        key = tuple(sorted((pair["number1"], pair["number2"])))
        lo, hi = pair["oddsLow"], pair["oddsHigh"]
        if key in prices or not 1 <= lo <= hi or not isfinite(hi):
            raise ValueError("invalid wide quote")
        prices[key] = lo
    favorite = min(odds, key=lambda n: (odds[n], n))
    market = evaluate({n: 1/o for n,o in odds.items()}, favorite, prices)
    ai = evaluate({h["number"]: h["aiProbability"] for h in horses}, favorite, prices)
    axis = max(sorted(odds), key=lambda n: ai["top"][n][2])
    holes = [n for n in sorted(odds) if sum(o < odds[n] for o in odds.values()) >= 5
             and ai["top"][n][2] > market["top"][n][2]]
    hole = max(holes, key=lambda n: ai["top"][n][2] - market["top"][n][2], default=None)
    return dict(favorite=favorite, axis=axis, hole=hole, market=market, ai=ai)


def check_time(rid, day, post, now, win, wide):
    if (wide["status"] not in {"verified_early_interim", "verified_interim"} or wide["raceID"] != rid
            or datetime.fromisoformat(wide["scheduledPostJST"]) != post
            or post.strftime("%Y%m%d") != day):
        return "schedule_or_status"
    stamps = []
    for e in (win, wide["freshnessEvidence"]):
        if (e["sourceProvider"] != "jra_official_web" or e["sourceRaceID"] != rid
                or e["sourceRaceDateJST"] != day):
            return "source_mismatch"
        stamp = datetime.fromisoformat(e["sourceUpdatedAtJST"])
        received = datetime.fromisoformat(e["receivedAtJST"])
        if not stamp <= received <= now or (now - stamp).total_seconds() > 120:
            return "stale_or_future"
        if wide["status"] == "verified_early_interim" and not 1440 <= (post-received).total_seconds() <= 1560:
            return "outside_window"
        stamps.append(stamp)
    if stamps[0] != stamps[1]:
        return "different_update"
    return "verified" if 1440 <= (post-now).total_seconds() <= 1560 else "outside_window"


def blend(model,pairs):
    # Normalize to three winners for regular finishes. Not a joint finish distribution.
    raw = {"%02d%02d" % tuple(sorted((p["number1"],p["number2"]))):1/sqrt(p["oddsLow"]*p["oddsHigh"]) for p in pairs}
    if set(raw)!=set(model):
        raise ValueError("different field")
    scale = 3/sum(raw.values())
    proxy = {t:v*scale for t,v in raw.items()}
    if max(proxy.values())>1:
        raise ValueError("invalid probability proxy")
    return {"win-derived":model,"wide-proxy":proxy,
            "half":{t:(model[t]+proxy[t])/2 for t in model}}


def challenger(ai, pairs):
    # Separate marginal forecast. Never feed into the joint risk distribution.
    probs = blend(ai["wide"], pairs)["half"]
    prices = {"%02d%02d" % tuple(sorted((p["number1"],p["number2"]))):p["oddsLow"] for p in pairs}
    eligible = [t for t,v in probs.items() if v >= .05 and v*prices[t] >= 1.10]
    return dict(wide=probs, virtualWide=sorted(eligible,key=lambda t:(-probs[t]*prices[t],t))[:3])
