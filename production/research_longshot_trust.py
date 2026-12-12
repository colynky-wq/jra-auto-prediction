"""Test a yearly reliability filter on conflicting outsider top picks."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from research_longshot_rank_changes import build_panel
from research_longshot_win_portfolio import fit, interval, standardize

FEATURES = ["price", "uplift", "margin", "consensus", "outsiderMass", "countDogs"]
HISTORY_END = pd.Timestamp("2026-11-28")


def conflicts(d):
    def best(column):
        order = d.sort_values([column, "odds", "number"], ascending=[False, True, True])
        return order.drop_duplicates("id").set_index("id")

    prior = best("prior")
    market = best("market").reindex(prior.index)
    adjusted = best("adjusted").reindex(prior.index)
    frame = prior[["day", "year", "number", "odds", "market", "prior", "win", "yen"]].copy()
    frame["otherNumber"] = market.number
    frame["otherYen"] = market.yen
    frame["price"] = np.log(prior.odds)
    frame["uplift"] = np.log(prior.prior / prior.market)
    frame["margin"] = np.log(prior.prior / market.prior)
    frame["consensus"] = prior.number.eq(adjusted.number)
    groups = d.groupby("id")
    frame["outsiderMass"] = groups.market.sum()
    frame["countDogs"] = groups.size()
    frame = frame[frame.number.ne(frame.otherNumber)].sort_values(["day", "year"])
    if (frame.win.ne(frame.yen.gt(0)).any() or (frame.yen.gt(0) & frame.otherYen.gt(0)).any()
            or not np.isfinite(frame[FEATURES].to_numpy(float)).all()
            or not frame.prior.between(0, 1, inclusive="neither").all()):
        raise ValueError("inconsistent predictions or settlement")
    return frame


def predict(train, test, *, features=FEATURES):
    if train.day.max() >= test.day.min():
        raise ValueError("training must precede evaluation")
    frame = pd.concat([train, test])
    mask = np.arange(len(frame)) < len(train)
    z = standardize(frame, mask, list(features)) if features else np.empty((len(frame), 0))
    x = np.column_stack([np.ones(len(frame)), z])
    offset = logit(frame.prior.to_numpy())
    y = train.win.to_numpy()

    def objective(beta):
        scores = offset[mask] + x[mask] @ beta
        penalty = np.r_[0, 50 * beta[1:]]
        loss = np.logaddexp(0, scores).sum() - y @ scores + .5 * beta @ penalty
        gradient = x[mask].T @ (expit(scores) - y) + penalty
        return loss, gradient

    beta = fit(objective, x.shape[1])
    return expit(offset[~mask] + x[~mask] @ beta)


def walk_forward(frame, years):
    evaluated = []
    for year in years:
        train = frame[frame.year.lt(year)]
        test = frame[frame.year.eq(year)].copy()
        test["corrected"] = predict(train, test)
        test["rawEV"] = test.odds * test.prior
        test["correctedEV"] = test.odds * test.corrected
        test["rawPass"] = test.rawEV.ge(1)
        test["correctedPass"] = test.correctedEV.ge(1)
        evaluated.append(test)
    return pd.concat(evaluated)


def paired_changes(part, selection):
    # Pair all rules by resampling the same calendar days, including days without entries.
    daily = pd.DataFrame({
        "day": part.day, "n": 1, "k": selection.astype(int),
        "hits": part.win, "selectedHits": part.win * selection,
        "pay": part.yen, "selectedPay": part.yen * selection,
    }).groupby("day").sum()
    if len(daily) < 20 or selection.sum() == 0:
        return {}
    size = len(daily)
    weights = np.random.default_rng(20261212).multinomial(size, np.full(size, 1/size), size=3000)
    n, k, hits, selected_hits, pay, selected_pay = (weights @ daily.to_numpy()).T
    usable = k > 0
    result = {}
    for key, total, subset, factor in (("hit", hits, selected_hits, 100), ("roi", pay, selected_pay, 1)):
        delta = factor * (subset[usable]/k[usable] - total[usable]/n[usable])
        result[key+"DeltaLow"], result[key+"DeltaHigh"] = np.quantile(delta, [.025, .975])
    return result


def score(part, period):
    rows = []
    for rule, selected in (("all", part.odds.gt(0)), ("raw", part.rawPass),
                           ("consensus", part.consensus), ("corrected", part.correctedPass)):
        group = part[selected]
        n = len(group)
        change = paired_changes(part, selected)
        bets = {"prior": 6*group.yen, "market": 6*group.otherYen,
                "split": 3*(group.yen + group.otherYen)}
        for ticket, paid in bets.items():
            stake = 600*n
            total = int(paid.sum())
            low, high = interval(group.day, paid/6)
            row = dict(period=period, rule=rule, ticket=ticket, available=len(part), played=n,
                       hits=int(paid.gt(0).sum()), hitPct=100*paid.gt(0).mean(), stake=stake,
                       paid=total, net=total-stake, roi=paid.mean()/6, low=low, high=high,
                       netWithoutLargest=total-stake-int(paid.max()) if n else None)
            if ticket == "prior":
                row.update(change)
            rows.append(row)
    return rows


def accuracy(f, period):
    rows = []
    ref = (f.prior-f.win)**2
    for model in ("market", "prior", "corrected"):
        p = f[model]
        error = (p-f.win)**2
        low, high = interval(f.day, error-ref)
        log_loss = -np.mean(f.win*np.log(p) + (1-f.win)*np.log1p(-p))
        rows.append(dict(period=period, model=model, n=len(f), hits=int(f.win.sum()),
                         expected=p.sum(), brier=error.mean(), logLoss=log_loss,
                         delta=(error-ref).mean(), low=low, high=high))
    return rows


def calibration_table(part, period):
    rows = []
    for selected, group in part.groupby("correctedPass"):
        low, high = interval(group.day,group.yen)
        rows.append(dict(period=period, selected=selected, races=len(group),
                         rawAgreements=int(group.rawPass.eq(selected).sum()),
                         rawExpectedHits=group.prior.sum(), expectedHits=group.corrected.sum(),
                         hits=int(group.win.sum()), hitPct=100*group.win.mean(),
                         expectedROI=100*group.correctedEV.mean(), roi=group.yen.mean(),
                         low=low, high=high, stake=600*len(group), paid=int(6*group.yen.sum()),
                         net=int(6*group.yen.sum()-600*len(group))))
    return rows


def report(panel, folder):
    all_years = conflicts(panel)
    frame = all_years[all_years.year.ge(2019)]
    if len(frame[frame.day.le(HISTORY_END)])!=3163 or len(frame[frame.day.gt(HISTORY_END)])!=6:
        raise ValueError("disagreement sample changed")
    test = walk_forward(frame, range(2022,2027))
    diagnostic = walk_forward(all_years[all_years.year.le(2021)], range(2019,2022))
    history = test[test.day.le(HISTORY_END)]
    panels = {str(year): group for year, group in history.groupby("year")}
    panels.update(early=history[history.year.le(2024)], recent=history[history.year.ge(2025)],
                  pooled=history, prerace=test[test.day.gt(HISTORY_END)])
    tables = [calibration_table(part, str(year)) for year, part in diagnostic.groupby("year")]
    tables.append(calibration_table(diagnostic, "diagnostic"))
    scores, errors = [], []
    for name, group in panels.items():
        tables.append(calibration_table(group, name))
        scores.extend(score(group, name))
        errors.extend(accuracy(group, name))
    pd.DataFrame([row for table in tables for row in table]).to_csv(
        folder/"calibration.csv", index=False, float_format="%.6f")
    pd.DataFrame(scores).to_csv(folder/"results.csv", index=False, float_format="%.6f")
    pd.DataFrame(errors).to_csv(folder/"accuracy.csv", index=False, float_format="%.10f")
    test[test.day.gt(HISTORY_END) | test.win.eq(1)].to_csv(folder/"audit.csv", float_format="%.8f")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book", "receipts", "output", "history", "report"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--pilot", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    report(build_panel(args, first_year=2016), args.report)
