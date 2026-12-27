"""Post-hoc paired comparison on the same races, at a fixed ¥600 total."""
import csv
from pathlib import Path
from collections import defaultdict
import numpy as np


def compare(rows, group, model):
    records = [x for x in rows if x['group'] == group and x['model'] == model]
    n = len(records)
    assert n == len({x['raceID'] for x in records}) > 0
    days = defaultdict(lambda: np.zeros(3))
    result = dict(group=group, model=model, races=n)
    net = {}
    for k in (2, 3):
        paid = np.array([int(x[f'paid{k}']) for x in records])
        assert all((p > 0) == int(x[f'hit{k}']) for p, x in zip(paid, records))
        net[k] = paid * (6 // k) - 600
        result[f'profitable{k}'] = int(sum(net[k] > 0))
        result[f'roi{k}'] = round(float(paid.mean()/k), 4)
        result[f'net{k}'] = int(net[k].sum())
        result[f'netExBest{k}'] = int(net[k].sum()-net[k].max())
    for x, v2, v3 in zip(records, net[2], net[3]):
        assert int(x['paid3']) >= int(x['paid2'])
        days[x['day']] += [1, int(v3>0)-int(v2>0), v3-v2]
    daily = np.array(list(days.values()))
    rng = np.random.default_rng(20261213)
    samples = daily[rng.integers(len(days), size=(10000,len(days)))].sum(axis=1)
    result['days'] = len(days)
    result['thirdROI'] = round(sum(int(x['paid3'])-int(x['paid2']) for x in records)/n,4)
    for j, label, unit in [(1,'profitRate',1),(2,'roi',600)]:
        diff = 100*samples[:,j]/(unit*samples[:,0])
        result[label+'DiffPP'] = round(100*daily[:,j].sum()/(unit*n),4)
        result[label+'LowPP'], result[label+'HighPP'] = np.percentile(diff,[2.5,97.5]).round(4)
    return result


if __name__ == '__main__':
    base = Path(__file__).resolve().parent
    with (base/'wide_cards.csv').open(encoding='utf8') as f:
        rows = list(csv.DictReader(f))
    output = [compare(rows,g,m) for g in ('paid','saved') for m in ('baseline','adjusted')]
    with (base/'fixed_budget.csv').open('w',encoding='utf8',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=output[0].keys(),lineterminator='\n')
        writer.writeheader()
        writer.writerows(output)
