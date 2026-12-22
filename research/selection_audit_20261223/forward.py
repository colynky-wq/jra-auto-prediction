"""Read-only holdout monitor; stdout only. No thresholds or frozen cards are edited."""
from collections import Counter
import json
from study import ROOT, Race, forecast, read, diagnostics, summarize, selection_bridge
from decision_review_v2 import build


def audit(root):
    counts=Counter()
    races=[]
    seen=set()
    for day in sorted(root.glob("20??????")):
        if not ("20261226" <= day.name <= "20270430"):
            continue
        if not (day/"PaceRecordingSchedule.json").exists():
            if (day/"decision_v2").exists():
                counts["daysMissingSchedule"]+=1
            continue
        summary=build(day)
        counts["scheduled"]+=summary["scheduled"]
        counts.update(summary["counts"])
        counts["outsideSchedule"]+=len(summary["outsideSchedule"])
        for rid,result in summary["races"].items():
            if rid in seen:
                raise ValueError("duplicate race")
            seen.add(rid)
            if result["status"]!="settled":
                continue
            record=read(day/"decision_v2"/(rid+".json"))
            if "half" not in record:
                counts["noHalf"]+=1
                continue
            w=record["officialWide"]
            f=forecast(record["horses"],w["pairs"])
            r=Race("forward",day,rid,record,w,f,set(result["top"]),result["winningWide"])
            half=[r.keys[i] for i in r.choose((r.ai+r.proxy)/2)]
            if half!=record["half"]["virtualWide"]:
                raise ValueError("inconsistent half selection")
            races.append(r)
    out=dict(coverage=dict(counts),comparable=len(races),researchOnly=True)
    if races:
        out["diagnostics"]=diagnostics(races)
        out["scores"]={m:summarize(races,m) for m in ("market","ai","half")}
        legs=selection_bridge(races)
        for label,flag in [("same",1),("new",0)]:
            subset=[l for l in legs if l["half"] and l["original"]==flag]
            out[label]=dict(count=len(subset),paid=sum(int(l["paid"]) for l in subset))
    return out


if __name__=="__main__":
    print(json.dumps(audit(ROOT/"reports"),default=lambda v:v.item(),indent=2,allow_nan=False))
