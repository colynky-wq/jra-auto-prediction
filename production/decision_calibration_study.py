"""Exploratory market-informed Wide benchmark, never used for live betting."""
from collections import Counter
from statistics import mean
from replay_decision_v2 import cases
from decision_review_v2 import key


from decision_v2 import blend


def study():
    report = {}
    for d,rid,p,w,f,top,paid in cases(Counter()):
        prices = {key(x["number1"],x["number2"]):x["oddsLow"] for x in w["pairs"]}
        for name,probs in blend(f["ai"]["wide"],w["pairs"]).items():
            score = mean((v-(t in paid))**2 for t,v in probs.items())
            frozen = f["ai"]["virtualWide"]
            eligible = [t for t,v in probs.items() if v>=.05 and v*prices[t]>=1.1]
            picks = sorted(eligible,key=lambda t:(-probs[t]*prices[t],t))[:3]
            if name=="win-derived":
                assert picks==frozen
            for day in (d.name,"all"):
                c = report.setdefault((name,day),Counter())
                c.update(races=1,loss=score,expectedOnOriginal=sum(probs[t] for t in frozen),
                         entries=int(bool(picks)),cost=100*len(picks),
                         expected=sum(probs[t] for t in picks),hits=sum(t in paid for t in picks),
                         payout=sum(paid.get(t,0) for t in picks))
    for k,c in sorted(report.items()):
        c["loss"] /= c["races"]
        print(*k,{m:round(v,8) for m,v in c.items()})


if __name__ == "__main__":
    study()
