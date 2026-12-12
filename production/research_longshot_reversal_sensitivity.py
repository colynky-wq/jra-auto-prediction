"""Stress test the dependence on seven early observations; no model selection."""
import numpy as np
import pandas as pd

from research_longshot_reversal import ROOT, END, P, classify, corrected, sample_ci, save


def audit(folder):
    d = pd.read_csv(ROOT/"longshot_value_20261213"/"ledger.csv",dtype={"id":str},
                    index_col="id",parse_dates=["day"])
    d = d[d.disagree & d.day.le(END)].copy()
    d["aiRest"] = 1-d.ai1-d.ai2
    d["category"] = classify(d.ai5)
    d["year"] = d.day.dt.year
    first = d.year.lt(2022)&d.category.eq("below")
    if first.sum()!=7:
        raise ValueError("initial cohort changed")
    ref = pd.read_csv(folder/"decisions.csv",dtype={"id":str},index_col="id")
    test = d[d.year.ge(2022)]
    pay = test.firstPay*5+test.secondPay
    old = test.ai5.ge(1)
    original = ref.loc[test.index,"newEV"].ge(1)
    rows = []
    for label,remove in [("standard",False),("dropSeven",True)]:
        for k in [5,10,20,50]:
            scores = []
            for y,g in test.groupby("year"):
                t = d[d.year.lt(y)&~(first & remove)]
                x = g[P].to_numpy(copy=True)
                for level,prior in t.groupby("category"):
                    obs = prior[["firstPay","secondPay"]].gt(0).sum().to_numpy()
                    exp = prior[P[:2]].sum().to_numpy()
                    x[g.category.eq(level).to_numpy(),:2] *= (obs+k)/(exp+k)
                x /= x.sum(1,keepdims=True)
                if k==10 and not np.allclose(x,corrected(t,g)):
                    raise ValueError("correction mismatch")
                scores.append((x[:,0]*g.firstodds*5+x[:,1]*g.secondodds)/6)
            mask = pd.concat(scores).reindex(test.index).ge(1)
            if label=="standard" and k==10 and not mask.equals(original):
                raise ValueError("reference mismatch")
            p = pay[mask]
            gain = (pay-600)*(mask.astype(int)-old.astype(int))
            lo,hi = sample_ci(test.day,gain.to_numpy()[:,None])
            rows.append(dict(mode=label,k=k,n=len(p),changed=mask.ne(original).sum(),
                             hits=p.gt(0).sum(),hitPct=100*p.gt(0).mean(),roi=p.mean()/6,
                             net=p.sum()-600*len(p),gainPerChance=gain.mean(),lo=lo[0],hi=hi[0]))
    save(rows,folder,"stress")


if __name__=="__main__":
    audit(ROOT/"longshot_reversal_20261213")
