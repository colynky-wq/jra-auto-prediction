"""Retrospective T10 diagnostic only. Require complete payouts and normal finishes."""
from collections import Counter
from pathlib import Path
from statistics import mean
from datetime import datetime
import json

from decision_v2 import forecast

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text())


def cases(reasons):
    for row in read(ROOT / "AlignedPortfolioReview.json")["races"]:
        if row["raceDate"] not in ("2026-12-12", "2026-12-13", "2026-12-20") or row["resultState"] != "matched":
            continue
        rid = row["raceID"]
        d = ROOT / "reports" / row["raceDate"].replace("-", "")
        saved = read(d / "jra_wide_pilot" / rid / "JRAWidePilotCapture.json")
        p, w = saved["prediction"], saved["officialWide"]
        now = datetime.fromisoformat(saved["recordedAtJST"])
        times = [datetime.fromisoformat(e["sourceUpdatedAtJST"])
                 for e in (p["winOddsFreshness"], w["freshnessEvidence"])]
        if not all(0 <= (now-t).total_seconds() <= 120 for t in times):
            reasons["age"] += 1
            continue
        if times[0] != times[1]:
            reasons["different_update"] += 1
            continue
        result = forecast(p["horses"], w["pairs"])
        finish = next(x for x in read(d / "ResultData.json") if x["raceID"] == rid)
        validation = next(x for x in read(d / "WideValidation.json")["races"] if x["raceID"] == rid)
        from decision_review_v2 import payouts
        top, paid = payouts(p["horses"], finish, validation)
        yield d, rid, p, w, result, top, paid


def replay():
    scores = {m: [] for m in ("market", "ai")}
    reasons = Counter()
    for _, _, _, _, result, top, paid in cases(reasons):
        for m in scores:
            model = result[m]
            picks = model["virtualWide"]
            scores[m].append((mean((v[2] - (n in top))**2 for n,v in model["top"].items()),
                              mean((v - (t in paid))**2 for t,v in model["wide"].items()),
                              len(picks)*100, sum(paid.get(t, 0) for t in picks)))
    print("excluded", reasons)
    for m, data in scores.items():
        horse, pair, cost, pay = zip(*data)
        print(m, len(data), mean(horse), mean(pair), sum(c > 0 for c in cost), sum(cost), sum(pay))


if __name__ == "__main__":
    replay()
