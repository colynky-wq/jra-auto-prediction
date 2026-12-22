"""Descriptive decomposition of frozen 10-minute pilot prices. No live selection."""
from collections import Counter, defaultdict
from itertools import combinations
from decision_review_v2 import key
from replay_decision_v2 import cases, read


def plans(f, prices, numbers):
    a = f["ai"]
    ranked = sorted(numbers,key=lambda n:(-a["top"][n][2],n))
    axis = ranked[0]
    fixed = a["virtualWide"]
    market = f["market"]["virtualWide"]
    picks = sorted(a["wide"],key=lambda t:(-a["wide"][t],t))
    firm = f["market"]["top"][f["favorite"]][0] >= .30
    flow = [key(axis,b) for b in ranked[1:4]]
    box = [key(*t) for t in combinations(ranked[:3],2)]
    for name,tickets in [
            ("market",market),("ai",fixed),("shared",sorted(set(fixed)&set(market))),
            ("ai-only",sorted(set(fixed)-set(market))),("market-only",sorted(set(market)-set(fixed))),
            ("first",fixed[:1]),("first2",fixed[:2]),("prob3",picks[:3]),
            ("flow",flow),("box",box),("switch",flow if firm else box),
            ("no-quoted-loss",fixed if all(prices[t]>=len(fixed) for t in fixed) else []),
            ("ai-firm" if firm else "ai-open",fixed)]:
        yield name,["W"+t for t in tickets]
    win = max(numbers,key=lambda n:a["top"][n][0])
    yield "win",["S"+key(win)]
    yield "place",["P"+key(axis)]
    yield "mix",["S"+key(win),"P"+key(axis),"W"+flow[0]]
    yield "trio-box4",["T"+key(*t) for t in combinations(ranked[:4],3)]
    yield "trio-axis5",["T"+key(axis,*t) for t in combinations(ranked[1:6],2)]


def study():
    rows = defaultdict(list)
    diagnosis = defaultdict(Counter)
    reasons = Counter()
    for d,rid,p,w,f,top,paid in cases(reasons):
        odds = {key(x["number1"],x["number2"]):x["oddsLow"] for x in w["pairs"]}
        nrs = sorted(f["ai"]["top"])
        payouts = {"W"+k:v for k,v in paid.items()}
        for prefix,folder in [("S","all_bet_payouts_v1/win"),("P","all_bet_payouts_v1/place"),
                              ("T","triple_payouts_v1/trio")]:
            values = read(d/folder/(rid+".json"))["payouts"]
            assert (prefix!="T" or set(values)=={key(*top)}) and (prefix!="P" or set(values)=={key(n) for n in top})
            assert prefix!="S" or (len(values)==1 and int(next(iter(values))) in top)
            payouts.update({prefix+k:v for k,v in values.items()})
        for name,tickets in plans(f,odds,nrs):
            if tickets:
                rows[name].append((d.name,rid,len(tickets)*100,sum(payouts.get(t,0) for t in tickets)))
        for m in ("market","ai"):
            for t,prob in f[m]["wide"].items():
                groups = [m+" all"]
                if prob>=.05 and prob*odds[t]>=1.1:
                    groups.append(m+" eligible")
                if t in f[m]["virtualWide"]:
                    groups.extend([m+" picks", m+(" <10" if odds[t]<10 else " 10-20" if odds[t]<20 else " 20+")])
                for group in groups:
                    diagnosis[group].update(n=1,expected=prob,hits=int(t in paid),
                                            forecastYen=100*prob*odds[t],quotedYen=round(100*odds[t]) if t in paid else 0,
                                            actualYen=paid.get(t,0))
    print("excluded",reasons)
    for k,v in diagnosis.items():
        print(k,{a:round(b,2) for a,b in v.items()})
    print("plan races hitR cost pay roi torigami drop-best-race daily-net")
    for name,records in rows.items():
        cost = sum(c for _,_,c,_ in records)
        pay = sum(p for _,_,_,p in records)
        _,_,dc,dp = max(records,key=lambda t:t[3]-t[2])
        days = sorted({r[0] for r in records})
        print(name,len(records),sum(p>0 for _,_,_,p in records),cost,pay,round(100*pay/cost,2),
              sum(0<p<c for _,_,c,p in records),round(100*(pay-dp)/(cost-dc),2) if cost>dc else None,
              {day:sum(p-c for d,_,c,p in records if day==d) for day in days})


if __name__ == "__main__":
    study()
