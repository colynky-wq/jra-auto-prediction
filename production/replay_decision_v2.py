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


def replay():
    scores = {m: [] for m in ("market", "ai")}
    reasons = Counter()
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
        top = {h["number"] for h in finish["horses"] if h.get("finishPosition") in (1,2,3)}
        pairs = next(x for x in read(d / "WideValidation.json")["races"] if x["raceID"] == rid)["pairs"]
        paid = {"%02d%02d" % tuple(sorted((x["number1"], x["number2"]))): x["payoutPer100Yen"]
                for x in pairs if x["hit"]}
        if len(top) != 3 or len(paid) != 3 or any({int(t[:2]), int(t[2:])} - top for t in paid):
            reasons["incomplete_result"] += 1
            continue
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
