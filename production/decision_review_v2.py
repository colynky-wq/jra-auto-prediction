"""Settle frozen V2 cards only from complete, matching race-level evidence."""
from collections import Counter
from datetime import datetime
from itertools import combinations
import json
from statistics import mean
from pathlib import Path

from decision_v2 import check_time, forecast, challenger


def key(*nums):
    return "".join(f"{n:02}" for n in sorted(nums))


def payouts(horses, result, validation):
    field = {h["number"] for h in horses}
    finished = result["horses"]
    if (len(field) != len(horses) or len(finished) != len(field)
            or {h["number"] for h in finished} != field
            or any(h.get("resultStatus") in ("取消","除外","出走取消","競走除外") for h in finished)):
        raise ValueError("field_changed")
    winners = [h for h in finished if h.get("finishPosition") in (1,2,3)]
    if len(winners) != 3 or {h["finishPosition"] for h in winners} != {1,2,3}:
        raise ValueError("irregular_finish")
    top = {h["number"] for h in winners}
    expected = {key(a,b) for a,b in combinations(top,2)}
    paid = {}
    for p in validation["pairs"]:
        if p["hit"]:
            t = key(p["number1"],p["number2"])
            amount = p["payoutPer100Yen"]
            if t in paid or type(amount) is not int or amount < 100:
                raise ValueError("invalid_payout")
            paid[t] = amount
    if set(paid) != expected:
        raise ValueError("payout_mismatch")
    return top, paid


def score(model, top, paid):
    tickets = model["virtualWide"]
    return dict(cost=100*len(tickets), payout=sum(paid.get(t,0) for t in tickets),
                topBrier=mean((v[2]-(int(n) in top))**2 for n,v in model["top"].items()),
                wideBrier=mean((v-(t in paid))**2 for t,v in model["wide"].items()),
                expectedHits=sum(model["wide"][t] for t in tickets),
                hits=sum(t in paid for t in tickets))


def review(schedule, record, result, validation):
    rid, day = schedule["raceID"], schedule["raceDate"].replace("-","")
    if (record["raceID"] != rid or record["day"] != day or record["version"] != 2
            or record["action"] != "hold" or record["researchOnly"] is not True):
        raise ValueError("identity")
    if record["status"] != "verified":
        return {"status":"held","reason":record["status"]}
    post = datetime.fromisoformat(record["scheduledPost"])
    if post != datetime.fromisoformat(schedule["scheduledPostJST"]):
        raise ValueError("post_changed")
    now = datetime.fromisoformat(record["recordedAt"])
    wide = record["officialWide"]
    if check_time(rid,day,post,now,record["win"],wide) != "verified":
        raise ValueError("invalid_time")
    frozen = forecast(record["horses"],wide["pairs"])
    if "half" in record:
        frozen["half"] = challenger(frozen["ai"], wide["pairs"])
    for k,v in json.loads(json.dumps(frozen)).items():
        if record[k] != v:
            raise ValueError("forecast_mismatch")
    if not result or not validation:
        return {"status":"pending"}
    for source in (result,validation):
        if source["raceID"] != rid or source["raceDate"] != schedule["raceDate"]:
            raise ValueError("wrong_result")
    top,paid = payouts(record["horses"],result,validation)
    settled = dict(status="settled", winningWide=paid, top=sorted(top),
                   **{m:score(record[m],top,paid) for m in ("ai","market")})
    if "half" in record:
        settled["half"] = score(dict(record["half"],top=record["ai"]["top"]),top,paid)
    return settled


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def index(rows, day):
    result = {}
    for r in rows:
        rid = r["raceID"]
        if rid in result or r["raceDate"].replace("-","") != day:
            raise ValueError("duplicate id or date mismatch")
        result[rid] = r
    return result


def build(folder):
    schedule = index(read(folder/"PaceRecordingSchedule.json")["races"],folder.name)
    results = folder/"ResultData.json"
    validation = folder/"WideValidation.json"
    finish = index(read(results) if results.exists() else [],folder.name)
    wide = index(read(validation)["races"] if validation.exists() else [],folder.name)
    records = {p.stem:p for p in (folder/"decision_v2").glob("*.json")}
    rows = {}
    for rid,r in schedule.items():
        try:
            rows[rid] = (review(r,read(records[rid]),finish.get(rid),wide.get(rid))
                         if rid in records else {"status":"no_record"})
        except (KeyError,TypeError,IndexError,ValueError,AttributeError,OSError) as exc:
            rows[rid] = dict(status="unresolved",reason=str(exc)[:80])
    ok = [r for r in rows.values() if r["status"]=="settled"]
    totals = {}
    for m in ("market","ai","half"):
        items = [r[m] for r in ok if m in r]
        totals[m] = {k:sum(x[k] for x in items) for k in ("cost","payout","expectedHits","hits")}
        totals[m].update(evaluated=len(items),participated=sum(x["cost"]>0 for x in items),
                         torigami=sum(0<x["payout"]<x["cost"] for x in items))
        for k in ("topBrier","wideBrier"):
            totals[m][k] = mean(x[k] for x in items) if items else None
    return dict(day=folder.name, researchOnly=True, scheduled=len(schedule),
                outsideSchedule=sorted(records.keys()-schedule.keys()),
                counts=Counter(r["status"] for r in rows.values()),totals=totals,races=rows)


def publish(folder):
    summary = build(folder)
    path = folder/"DecisionReviewV2.json"
    path.write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf8")
    print("DECISION_V2_REVIEW",folder.name,summary["counts"])


if __name__ == "__main__":
    import sys
    print(json.dumps(build(Path(sys.argv[1])),ensure_ascii=False,indent=2))
