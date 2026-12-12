"""Post-hoc sensitivity to every fixed split of six units over three ranks."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def decompose(panel):
    # Only one ticket can pay. Recover the contribution of each rank by differencing.
    ordered = panel.sort_values("horses")
    if (ordered.horses.tolist()!=[1,2,3] or ordered.stake.nunique()!=1
            or ordered.races.nunique()!=1 or not ordered.stake.eq(600*ordered.races).all()):
        raise ValueError("need three nested equal-budget comparisons")
    cumulative = ordered.paid.to_numpy()/(6//ordered.horses.to_numpy())
    amounts = np.diff(cumulative,prepend=0)
    hits = np.diff(ordered.hits.to_numpy(),prepend=0)
    if (amounts<0).any() or (hits<0).any() or (amounts%10).any():
        raise ValueError("inconsistent payout or hit count")
    return int(ordered.stake.iloc[0]),amounts,hits


def allocations(folder):
    history = pd.read_csv(folder/"simulation.csv").query("order=='model'")
    replay = pd.read_csv(folder/"prerace.csv").query("period=='replay' and order=='model'")
    rows = []
    for rule,group in history.groupby("rule"):
        panels = {str(year):decompose(data) for year,data in group.groupby("period")}
        panels["later"] = decompose(replay[replay.rule.eq(rule)])
        for first in range(7):
            for second in range(7-first):
                units = np.array([first,second,6-first-second])
                row = dict(rule=rule,first=100*first,second=100*second,third=100*units[2])
                for key,(stake,paid,hits) in panels.items():
                    row[key+"Hits"] = int(hits[units>0].sum())
                    row[key+"Net"] = int(units@paid)-stake
                    row[key+"Pct"] = 100*(units@paid)/stake
                rows.append(row)
    return pd.DataFrame(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    folder = parser.parse_args().folder
    allocations(folder).to_csv(folder/"allocations.csv",index=False,float_format="%.5f")
