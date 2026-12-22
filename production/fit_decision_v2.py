"""Offline conditional likelihood. Final odds are proxies, never live features."""
from pathlib import Path
import duckdb
import numpy as np


def fit():
    history = str(Path(__file__).with_name("production_history.parquet"))
    rows = duckdb.execute("""
        select year(日付), list(単勝オッズ order by 着順, 馬番)
        from read_parquet(?) where not 障害 and year(日付) between 2014 and 2025
        group by レースID, year(日付)
        having count(*)=max(頭数) and count(distinct 馬番)=count(*)
        and count(*) between 4 and 18 and count(単勝オッズ)=count(*)
        and min(単勝オッズ)>=1 and isfinite(max(単勝オッズ))
        and count(*) filter(着順<=3)=3
        and count(distinct 着順) filter(着順 in (1,2,3))=3
    """, [history]).fetchall()
    train = np.array([year < 2025 for year, _ in rows])
    print("train, 2025", train.sum(), (~train).sum())
    logits = np.full((len(rows), 18), -np.inf)
    for i, (_, odds) in enumerate(rows):
        logits[i, :len(odds)] = -np.log(odds)
    for rank in (1, 2):
        x = logits[:, rank:]
        def loss(power):
            return np.log(np.exp(x * power).sum(axis=1)) - power * x[:, 0]
        best = min(range(40, 121), key=lambda p: loss(p / 100)[train].mean()) / 100
        print(rank + 1, best, "2025 log loss", loss(1)[~train].mean(), loss(best)[~train].mean())


if __name__ == "__main__":
    fit()
