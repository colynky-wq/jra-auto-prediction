"""Compare first-place rates for longshots, with year-separated validation."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


HASHES = {2025: "f5f1a3f232fff8ab9e94ddf0cd7dd55294045e27e29af45017aadef7eef4c3dc",
          2026: "d9fb93ea22a9342245d7aca221b5e4c58ae7c76ff85e5c7aaca471d4cadd6bb3"}


def starters(path, year):
    if hashlib.sha256(path.read_bytes()).hexdigest() != HASHES[year]:
        raise ValueError("unexpected prepared history")
    d = pd.read_parquet(path)
    full = d.groupby("レースID")["馬番"].transform("size").eq(d["頭数"])
    d = d.loc[full].copy()
    g = d.groupby("レースID")
    if (d.duplicated(["レースID", "馬番"]).any() or d["障害"].any()
            or not d["日付"].dt.year.eq(year).all() or not d["勝ち"].eq(d["着順"].eq(1)).all()
            or not all(d["着順"].eq(k).groupby(d["レースID"]).sum().eq(1).all() for k in (1,2,3))
            or not g["馬番"].size().eq(g["頭数"].first()).all()
            or not np.isfinite(d[["単勝オッズ","人気"]]).all().all()):
        raise ValueError("ambiguous race outcome or starter set")
    d["longshot"] = d["人気"].ge(6) & d["単勝オッズ"].ge(10)
    d["longshotWon"] = d["longshot"] & d["勝ち"].eq(1)
    return d


def conditions(h):
    prior = h["間隔日数"].gt(0)
    return {
        "前走0.5秒差以内": (prior & h["前走秒差"].notna(), h["前走秒差"].le(0.5 + 1e-8)),
        "前走上がり最速から0.3秒以内": (prior & h["前走上がり差"].notna(), h["前走上がり差"].le(.3 + 1e-8)),
        "前走3番人気以内": (prior & h["前走人気"].ge(1), h["前走人気"].le(3)),
        "距離200m以上短縮": (prior & h["前走距離"].gt(0), h["前走距離"] - h["距離"] >= 200),
        "芝ダート替わり": (prior & h["前走芝ダ"].isin(["芝","ダ"]), h["前走芝ダ"].ne(h["芝ダ"])),
        "斤量2kg以上減": (prior & h["前走斤量"].gt(0), h["斤量変化"].le(-2)),
        "近5走以内に1勝以上": (prior & h["過去5走1着率"].notna(), h["過去5走1着率"].gt(0)),
        "過去の初角が前方3分の1": (prior & h["出走数"].gt(0), h["脚質初角"].le(1/3)),
        "前走から14〜56日": (prior, h["間隔日数"].between(14,56)),
    }


def adjusted_ratio(table):
    # Mantel-Haenszel risk ratio. Strata without both exposures get zero weight.
    n0, n1, w0, w1 = np.moveaxis(table, -1, 0)
    total = np.maximum(n0+n1, 1)
    return (w1*n0/total).sum(axis=-1) / (w0*n1/total).sum(axis=-1)


def horse_rows(d, year):
    h = d[d.longshot].copy()
    odds = np.digitize(h["単勝オッズ"], [12,15,20,30,50,80,120,200])
    popularity = np.digitize(h["人気"], [8,10,13])
    h["stratum"] = 9*popularity + odds
    days = np.sort(d["日付"].unique())
    rng = np.random.default_rng(20261212)
    draws = rng.multinomial(len(days), np.full(len(days), 1/len(days)), size=3000)
    rows = []
    for name, (eligible, condition) in conditions(h).items():
        part = h.loc[eligible]
        yes = condition[eligible].astype(int).to_numpy()
        won = part["勝ち"].to_numpy()
        table = np.zeros((len(days),36,4))
        idx = (np.searchsorted(days,part["日付"]),part.stratum)
        np.add.at(table, idx, np.stack([1-yes, yes, won*(1-yes), won*yes],axis=1))
        simulated = (draws @ table.reshape(len(days),-1)).reshape(-1,36,4)
        low, high = np.quantile(adjusted_ratio(simulated),[.025,.975])
        row = dict(year=year,condition=name,adjustedRR=adjusted_ratio(table.sum(axis=0)),
                   lower95=low,upper95=high,missing=len(h)-len(part))
        for label, value in (("yes",1),("no",0)):
            group = part.loc[yes==value]
            row[label+"N"] = len(group)
            row[label+"Wins"] = int(group["勝ち"].sum())
            row[label+"WinPct"] = 100*group["勝ち"].mean()
            row[label+"ReturnPct"] = 100*(group["勝ち"]*group["単勝オッズ"]).mean()
        rows.append(row)
    return pd.DataFrame(rows)


def race_rows(d, year):
    g = d.groupby("レースID")
    r = g.agg(field=("馬番","size"), turf=("芝ダ","first"), distance=("距離","first"),
              category=("クラス","first"), won=("longshotWon","max"), outsiders=("longshot","sum"))
    r["winOddsSum"] = (d["longshotWon"]*d["単勝オッズ"]).groupby(d["レースID"]).sum()
    # At ties the shortest price still defines the favourite's odds.
    r["fav"] = g["単勝オッズ"].min()
    rows = []
    for name, mask in (("1番人気が3倍以上",r.fav.ge(3)),("16頭以上",r.field.ge(16)),
                       ("芝",r.turf.eq("芝")),("1400m以下",r.distance.le(1400)),("未勝利",r.category.eq("未勝利"))):
        for member in (True,False):
            group = r[mask.eq(member)]
            rows.append(dict(year=year, condition=name, matches=member,races=len(group),
                             wins=int(group.won.sum()), winPct=100*group.won.mean(),
                             meanOutsiders=group.outsiders.mean(),outsiderStarts=int(group.outsiders.sum()),
                             perHorseWinPct=100*group.won.sum()/group.outsiders.sum(),
                             perHorseReturnPct=100*group.winOddsSum.sum()/group.outsiders.sum()))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    horse, race, panel, bands = [], [], [], []
    for year in HASHES:
        d = starters(args.cache/f"full{year%100}.parquet",year)
        horse.append(horse_rows(d,year))
        race.extend(race_rows(d,year))
        h = d[d.longshot].copy()
        panel.append(dict(year=year,start=str(d["日付"].min().date()),end=str(d["日付"].max().date()),
                          races=d["レースID"].nunique(),starters=len(d),longshots=len(h),
                          wins=int(h["勝ち"].sum()),returnPct=100*(h["勝ち"]*h["単勝オッズ"]).mean()))
        for lo,hi in ((10,20),(20,50),(50,100),(100,np.inf)):
            group = h[h["単勝オッズ"].between(lo,hi,inclusive="left")]
            bands.append(dict(year=year,minOdds=lo,exclusiveMaxOdds=hi,starts=len(group),
                              wins=int(group["勝ち"].sum()),winPct=100*group["勝ち"].mean()))
    candidates = horse[0].query("yesWins>=30 and noWins>=30").nlargest(3,"adjustedRR").condition.tolist()
    result = pd.concat(horse).assign(selected=lambda f:f.condition.isin(candidates))
    for name,frame in (("horse",result),("race",pd.DataFrame(race)),("odds",pd.DataFrame(bands))):
        frame.to_csv(args.output/(name+".csv"),index=False,float_format="%.8f")
    (args.output/"panels.json").write_text(json.dumps(panel,indent=2)+"\n")


if __name__ == "__main__":
    main()
