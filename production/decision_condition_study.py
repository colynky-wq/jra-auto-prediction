"""Fixed historical challengers. No selections or live predictions are published."""
import numpy as np
import pandas as pd
import duckdb
from pathlib import Path
from sklearn.ensemble import HistGradientBoostingClassifier
from decision_history_study import compare


def panel():
    x = duckdb.execute("""
        with h as (
          select レースID rid, 日付 dt, 馬番 num, 馬キー horse, 単勝オッズ odds,
                 着順 pos, 頭数 n, 距離 dist, 芝ダ surface, 増減 change, 馬体重 weight,
                 if(初角 between 1 and 頭数 and 頭数>1,(初角-1)/(頭数-1),null) rel
          from read_parquet(?) where not 障害 and year(日付) between 2014 and 2026
          qualify count(*) over(partition by 馬キー,日付)=1
        ), lagged as (
          select *, avg(rel) over(partition by horse order by dt rows between 3 preceding and 1 preceding) style,
                 datediff('day',lag(dt) over w,dt) rest, dist-lag(dist) over w delta,
                 if(lag(surface) over w is null,null,cast(surface!=lag(surface) over w as int)) switched
          from h window w as (partition by horse order by dt)
        ), good as (
          select rid from lagged group by rid
          having count(*) between 8 and 18 and min(n)=count(*) and max(n)=count(*)
          and count(distinct num)=count(*) and count(horse)=count(*) and count(odds)=count(*)
          and min(odds)>=1 and isfinite(max(odds)) and count(*) filter(pos<=3)=3
          and count(distinct pos) filter(pos in (1,2,3))=3
        )
        select * from lagged join good using(rid) order by dt,rid,odds,num
    """, [str(Path(__file__).with_name("production_history.parquet"))]).df()
    assert (x.rest.dropna()>0).all()
    g = x.groupby("rid",sort=False)
    x["rank"] = g.odds.rank(method="min")
    x["grass"] = x.surface.eq("芝").astype(int)
    x["front"] = x["style"].le(1/3).astype(int)
    x["pressure"] = g.front.transform("sum") - x.front
    x["weightMove"] = x.change.abs()
    x["winShare"] = (1/x.odds)/(1/x.odds).groupby(x.rid).transform("sum")
    x["top"] = x.pos.between(1,3)
    x["favorite"] = g.cumcount().eq(0)
    fav = x[x.favorite].set_index("rid")
    for col in ("odds","winShare","style","rest","delta","weightMove","top"):
        x["fav_"+col] = x.rid.map(fav[col])
    x["joint"] = x.top & ~x.fav_top
    x["miss"] = ~x.fav_top
    x["venue"] = x.rid.str.slice(4,6)
    # Historical proxy only. Skip the latest same-surface race to leave time for results.
    # Residual compares actual front-runner podium count with market exposure.
    x["frontResidual"] = x.front*(x.top.astype(int)-3*x.winShare)
    keys=["dt","venue","surface"]
    local=x.groupby(keys+["rid"],as_index=False).frontResidual.sum().sort_values(keys+["rid"])
    local["track"] = local.groupby(keys).frontResidual.transform(
        lambda y: y.shift(2).expanding().mean())
    x["track"] = x.rid.map(local.set_index("rid").track)
    x["frontTrack"] = x["track"]*x.front
    return x


def main():
    x = panel()
    print("fields",x.rid.nunique(),"train",x[x.dt.dt.year<2025].rid.nunique(),flush=True)
    market = ["odds","winShare","rank","n","fav_odds","fav_winShare"]
    pace = market+["dist","grass","style","pressure","fav_style"]
    extra = pace+["weight","change","weightMove","delta","switched","rest","fav_weightMove","fav_rest","fav_delta"]
    for target,subset in [("miss",x[x.favorite]),("top",x),("joint",x[x["rank"]>=6])]:
        train = subset[subset.dt.dt.year<2025]
        test = subset[subset.dt.dt.year>=2025].copy()
        for name,cols in [("market",market),("pace",pace),("full",extra),("track",extra+["track","frontTrack"])]:
            model = HistGradientBoostingClassifier(max_iter=70,learning_rate=.07,max_leaf_nodes=10,
                        min_samples_leaf=120,early_stopping=False,random_state=240)
            model.fit(train[cols],train[target])
            test[name] = model.predict_proba(test[cols])[:,1]
            test[name+"_loss"] = (test[name]-test[target])**2
        for year,q in test.groupby(test.dt.dt.year):
            by_race=q.groupby(["dt","rid"],sort=False)[["market_loss","pace_loss","full_loss","track_loss"]].mean()
            a,b,c,t = by_race.to_numpy().T
            days=by_race.index.get_level_values(0).to_numpy()
            print(target,year,len(a),"market to full",np.round(compare(days,a,c),8).tolist(),
                  "pace to full",np.round(compare(days,b,c),8).tolist())
            print("full to track",np.round(compare(days,c,t),8).tolist())
            for m in ("market","pace","full","track"):
                ix = (q.nlargest(len(q)//5,m).index if target=="miss"
                      else q.groupby("rid",sort=False)[m].idxmax())
                z=q.loc[ix]
                print(m,len(z),int(z[target].sum()),round(z[m].sum(),1),flush=True)
            if target=="miss":
                for name,cond in [("rest90",q.rest>=90),("move10",q.weightMove>=10),
                                  ("dist400",q.delta.abs()>=400),("front4",q.front.eq(1)&q.pressure.ge(4))]:
                    print(year,name,int(cond.sum()),int(q.loc[cond,target].sum()),round(q.loc[cond,"market"].sum(),1))


if __name__=="__main__":
    main()
