"""Offline comparison of race-dependent calibration for coherent Wide probabilities."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import softmax

import formal_portfolio_capture as capture
from aligned_portfolio_review import wide_results
from evaluate_longshot_top3_v2 import aligned_candidates, verified_fresh_win_odds
from inspect_frozen_win_probabilities import official_podium
from jra_wide_pilot import frozen_models
from longshot_top3_v2_runtime import path_for
from research_longshot_wide_coherent import (
    build_races, combinations_for_field, fit, outcome_probabilities, pair_marginals, softmax_by_race,
)
from research_longshot_wide_odds_replay import frozen_coherent_field
from train_longshot_top3 import odds_underdog


MARKET = {"spec": "market"}
PENALTIES = (0.001, 0.01, 0.1)
CUTOFF = pd.Timestamp("2025-09-01")
PAYOUT_SHA = "6ec81710c38f9be307232121099ea69221f798add367fe0515abd35dcb29d4c2"
T10_SHA = "1237ef51520bb61485e6be8b86686be1b727183bcf4bbe2dbd614fd641069d91"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def design(race, base):
    n = (1 + int(np.sqrt(1 + 8 * race.pair_count))) // 2
    _, triples, _ = combinations_for_field(n)
    market = outcome_probabilities(race, MARKET)
    top3 = np.bincount(triples.ravel(), weights=np.repeat(market, 3), minlength=n)
    context = np.array([(n - 13) / 5, (top3.max() - 0.7) / 0.2])
    # Any race-level constant cancels from the softmax.
    signals = np.column_stack((np.log(market), np.log(base / market)))
    signals -= signals.mean(axis=0)
    return (signals[:, :, None] * context[None, None, :]).reshape(len(triples), 4)


def fit_corrections(races, baseline):
    if not races or any(r.day.year != 2025 or r.observed is None for r in races):
        raise ValueError("expected observed races exclusively from 2025")
    masses = [outcome_probabilities(r, baseline) for r in races]
    features = np.concatenate([design(r, p) for r, p in zip(races, masses, strict=True)])
    scale = np.maximum(features.std(axis=0), 1e-8)
    x = features / scale
    base = np.log(np.concatenate(masses))
    sizes = np.array([len(p) for p in masses])
    starts = np.r_[0, sizes.cumsum()[:-1]]
    winners = starts + np.array([r.observed for r in races])
    observed = x[winners].mean(axis=0)

    def objective(beta, penalty):
        logits = base + x @ beta
        probs, log_total = softmax_by_race(logits, starts, sizes)
        loss = (log_total - logits[winners]).mean() + 0.5 * penalty * (beta @ beta)
        gradient = x.T @ probs / len(races) - observed + penalty * beta
        return loss, gradient

    corrections = {}
    for penalty in PENALTIES:
        out = minimize(objective, np.zeros(4), args=(penalty,), jac=True, method="L-BFGS-B",
                       options={"ftol": 1e-12, "gtol": 1e-8})
        if not out.success or not np.isfinite(out.x).all():
            raise ValueError(out.message)
        corrections[penalty] = {"penalty": penalty, "coefficients": (out.x / scale).tolist()}
    return corrections


def distribution(race, base, correction):
    if correction is None:
        return base
    return softmax(np.log(base) + design(race, base) @ correction["coefficients"])


def forecast(race, pairs, outcomes):
    q = pair_marginals(race, outcomes)[race.candidate_edges]
    chosen = np.argsort(-q, kind="stable")[:3]
    if len(chosen) != 3:
        raise ValueError("missing candidate pairs")
    return q, chosen, [tuple(map(int, pair)) for pair in pairs[chosen]]


def score(q, truth, chosen, outcomes, winner):
    prob = q.clip(1e-12, 1-1e-12)
    return dict(brier=float(np.square(q-truth).mean()),
                logloss=float(-np.where(truth, np.log(prob), np.log1p(-prob)).mean()),
                podiumLogloss=float(-np.log(outcomes[winner])),
                hit2=int(truth[chosen[:2]].any()), hit3=int(truth[chosen].any()))


def compare_history(races, source, baseline, models):
    numbers = source[["a", "b"]].to_numpy()
    labels = source.hit.to_numpy(bool)
    ids = source.raceID.to_numpy()
    rows = []
    for race in races:
        samples = race.pair_rows
        base = outcome_probabilities(race, baseline)
        for name, correction in models.items():
            outcomes = distribution(race, base, correction)
            q, chosen, tickets = forecast(race, numbers[samples], outcomes)
            rows.append(dict(model=name, raceID=ids[samples[0]], day=str(race.day.date()), tickets=tickets,
                             **score(q, labels[samples], chosen, outcomes, race.observed)))
    return pd.DataFrame(rows)


def summarize(rows):
    return dict(races=len(rows), days=rows.day.nunique(), equalRaceBrier=float(rows.brier.mean()),
                equalRaceLogloss=float(rows.logloss.mean()), podiumLogloss=float(rows.podiumLogloss.mean()),
                hits2=int(rows.hit2.sum()), hits3=int(rows.hit3.sum()))


def choose(summary):
    base = summary["baseline"]
    eligible = {
        name: row for name, row in summary.items()
        if row["equalRaceBrier"] <= base["equalRaceBrier"]
        and row["equalRaceLogloss"] <= base["equalRaceLogloss"]
        and row["hits3"] >= base["hits3"]
    }

    def key(name):
        row = eligible[name]
        # A tie with the baseline preserves the baseline.
        return -row["hits3"], row["equalRaceBrier"], -float(name) if name != "baseline" else -np.inf
    return min(eligible, key=key)


def attach_payouts(rows, evidence):
    if evidence.duplicated(["raceID", "a", "b"]).any() or not np.isfinite(evidence.payout).all():
        raise ValueError("ambiguous or missing payout")
    if ((evidence.payout < 0) | (evidence.payout % 1 != 0)).any():
        raise ValueError("invalid payout")
    if not evidence.payout.gt(0).eq(evidence.hit.eq(1)).all():
        raise ValueError("payout / outcome disagreement")
    keys = {(r.raceID, (r.a, r.b)): int(r.payout) for r in evidence.itertuples()}
    observed = []
    for item in rows.to_dict("records"):
        values = [keys.get((item["raceID"], pair)) for pair in item["tickets"]]
        if all(v is not None for v in values):
            observed.append(attach(item, values))
    complete = pd.DataFrame(observed)
    if complete.empty:
        raise ValueError("no comparable payouts")
    model_count = rows.model.nunique()
    common = complete.groupby("raceID").model.nunique().eq(model_count)
    return complete[complete.raceID.isin(common[common].index)].copy()


def attach(row, values):
    for k in (2, 3):
        paid = sum(values[:k])
        if (paid > 0) != bool(row[f"hit{k}"]):
            raise ValueError("payout / selected pair outcome mismatch")
        row[f"paid{k}"] = paid
    return row


def settle_summary(rows):
    result = {}
    for name, group in rows.groupby("model"):
        metrics = summarize(group)
        for n in (2, 3):
            paid = int(group[f"paid{n}"].sum())
            stake = len(group)*n*100
            metrics[f"card{n}"] = dict(hits=int(group[f"hit{n}"].sum()),
                                      hitPct=100*group[f"hit{n}"].mean(), paidYen=paid, stakeYen=stake,
                                      roiPct=100*paid/stake)
        result[name] = metrics
    return result


def replay_t10(book, snapshots, reference, baseline, models):
    audit = json.loads((book/"AlignedPortfolioReview.json").read_text())
    if (audit["projectionState"] != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("verified audit required")
    excluded = {(r["raceDate"], r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    aligned = {(r["raceDate"], r["raceID"]): r for r in audit["races"] if r["resultState"] == "matched"}
    rows = []
    for (day, rid), raw in reference.groupby(["date", "raceID"]):
        if (day, rid) not in aligned or (day, rid) in excluded:
            raise ValueError(f"invalid evaluation race {rid}")
        entry = aligned[day, rid]
        frozen = capture.load(book, day, rid)
        if frozen["fingerprint"] != entry["inputFingerprint"]:
            raise ValueError("T-10 fingerprint mismatch")
        race = frozen["prediction"]
        saved = json.loads(path_for(snapshots, day, rid).read_text())
        if not aligned_candidates(race, saved):
            raise ValueError("missing frozen candidates")
        horses = sorted(race["horses"], key=lambda h: h["number"])
        longshot = odds_underdog([h["popularity"] for h in horses], [h["odds"] for h in horses])
        field, all_pairs = frozen_coherent_field(race, horses, longshot, saved)
        pairs = all_pairs[field.candidate_edges]
        base = outcome_probabilities(field, baseline)
        forecasts = {name: distribution(field, base, correction) for name, correction in models.items()}
        candidates = {name: forecast(field, pairs, p) for name, p in forecasts.items()}
        fresh, _ = verified_fresh_win_odds(race)
        # Outcome evidence is read after all forecasts are computed.
        numbers = np.array([h["number"] for h in horses])
        podium = official_podium(entry["actualFinish"], numbers.tolist(), 3, rid)
        payouts = wide_results(book, race, podium)
        _, triples, _ = combinations_for_field(len(horses))
        winner, = np.flatnonzero(np.isin(numbers[triples], list(podium)).all(axis=1))
        truth = np.isin(pairs, list(podium)).all(axis=1)
        for name, (q, chosen, tickets) in candidates.items():
            values = [payouts[f"{a:02d}{b:02d}"][1] for a, b in tickets]
            if name == "baseline":
                original = raw.sort_values("ticket")
                if (original.ticket.tolist() != [1, 2, 3] or original.payout.tolist() != values
                        or not np.array_equal(tickets, original[["a", "b"]])
                        or not np.allclose(q[chosen], original.pairProbability, rtol=0, atol=1e-10)):
                    raise ValueError(f"reference card or payout mismatch {rid}")
            row = dict(model=name, raceID=rid, day=day, fresh=bool(fresh), tickets=tickets,
                       **score(q, truth, chosen, forecasts[name], winner))
            rows.append(attach(row, values))
    return pd.DataFrame(rows), audit["generatedAtJST"]


def paired(rows):
    columns = ["brier", "logloss", "hit2", "hit3", "paid2", "paid3"]
    base = rows[rows.model.eq("baseline")].set_index("raceID")
    result = {}
    for name, sample in rows[~rows.model.eq("baseline")].groupby("model"):
        other = sample.set_index("raceID")
        if set(base.index) != set(other.index):
            raise ValueError("unmatched races")
        delta = other[columns] - base[columns]
        result[name] = {}
        for k in (2, 3):
            column = delta[f"hit{k}"]
            by_day = delta[f"paid{k}"].groupby(other.day).sum()
            result[name][str(k)] = dict(hitGains=int(column.gt(0).sum()), hitLosses=int(column.lt(0).sum()),
                                       payoutDeltaYen=int(by_day.sum()), daysUp=int(by_day.gt(0).sum()),
                                       daysDown=int(by_day.lt(0).sum()),
                                       largestDayGainYen=int(by_day.max()), worstDayLossYen=int(by_day.min()),
                                       changedCards=sum(set(a[:k]) != set(b[:k]) for a, b in
                                                        zip(other.tickets, base.loc[other.index].tickets, strict=True)))
    return result


def changed_cards(rows):
    baseline = rows[rows.model.eq("baseline")].set_index("raceID")
    new = rows[rows.model.eq("context")].set_index("raceID")
    changed = []
    for rid, race in baseline.iterrows():
        candidate = new.loc[rid]
        for k in (2, 3):
            first, second = race.tickets[:k], candidate.tickets[:k]
            if set(first) != set(second):
                changed.append(dict(raceID=rid, day=race.day, count=k, baselinePairs=first,
                                    contextPairs=second, baselinePaid=int(race[f"paid{k}"]),
                                    contextPaid=int(candidate[f"paid{k}"])))
    return pd.DataFrame(changed)


def day_bootstrap(rows):
    """Paired 2026 score differences, resampling complete meeting dates."""
    metrics = ["brier", "logloss", "hit2", "hit3"]
    base = rows[rows.model.eq("baseline")].set_index("raceID")
    context = rows[rows.model.eq("context")].set_index("raceID").loc[base.index]
    delta = (context[metrics] - base[metrics]).groupby(base.day).agg(["sum", "size"])
    draws = np.random.default_rng(20261212).integers(len(delta), size=(10000, len(delta)))
    return {
        m: np.percentile(
            delta[(m, "sum")].to_numpy()[draws].sum(axis=1)
            / delta[(m, "size")].to_numpy()[draws].sum(axis=1), [2.5, 97.5]
        ).tolist()
        for m in metrics
    }


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n")


def run(cache, artifact, book, snapshots, output):
    output.mkdir(parents=True, exist_ok=True)
    full = pd.read_parquet(cache/"full25.parquet")
    pairs = pd.read_parquet(cache/"pairs25.parquet")
    training = pairs[pairs.date.lt(CUTOFF)].reset_index(drop=True)
    validation = pairs[pairs.date.ge(CUTOFF)].reset_index(drop=True)
    archived = frozen_models()["coherentV2"]
    earlier = build_races(full, training)
    base, = fit(earlier, "coherentV2", [archived["penalty"]])
    learned = fit_corrections(earlier, base)
    candidates = {"baseline": None, **{str(k): v for k, v in learned.items()}}
    scores = compare_history(build_races(full, validation), validation, base, candidates)
    summary = {name: summarize(frame) for name, frame in scores.groupby("model")}
    selected = choose(summary)
    diagnostic = min((x for x in summary if x != "baseline"),
                     key=lambda x: (summary[x]["equalRaceBrier"], -float(x)))
    compare_name = diagnostic if selected == "baseline" else selected
    selection = dict(summary=summary, selected=selected, assessed=compare_name,
                     assessedAsDiagnostic=selected == "baseline")
    all25 = build_races(full, pairs)
    final, = fit(all25, "coherentV2", [archived["penalty"]])
    for key in ("coefficients", "mean", "scale"):
        if not np.allclose(archived[key], final[key], rtol=0, atol=1e-10):
            raise ValueError("retrained baseline is incompatible with the stored pilot")
    model = fit_corrections(all25, final)[float(compare_name)]
    frozen = {"baseline": final, "context": model}
    write(output/"selection.json", selection)
    write(output/"models.json", frozen)

    later = pd.read_parquet(cache/"pairs26.parquet")
    full26 = pd.read_parquet(cache/"full26.parquet")
    payout_path = artifact/"longshot_wide_coherent/verified_payout_pairs_2026.csv"
    ref_path = artifact/"longshot_wide_portfolio_t10/tickets_t10.csv"
    if sha(payout_path) != PAYOUT_SHA or sha(ref_path) != T10_SHA:
        raise ValueError("historical evidence hashes changed")
    assess = {"baseline": None, "context": model}
    rows = compare_history(build_races(full26, later), later, final, assess)
    payout = attach_payouts(rows, pd.read_csv(payout_path, dtype={"raceID": str}))
    ref = pd.read_csv(ref_path, dtype={"raceID": str})
    ref = ref[(ref.model == "coherentV2") & (ref.policy == "pairRank")]
    if ref.raceID.nunique() != 80 or len(ref) != 240:
        raise ValueError("incomplete frozen panel")
    t10, audit = replay_t10(book, snapshots, ref, final, assess)
    if len(t10) != 160 or rows.raceID.nunique() != 2829:
        raise ValueError("archived evaluation coverage changed")
    sources = {p.name: sha(p) for p in [*sorted(cache.glob("*.parquet")), payout_path, ref_path]}
    result = dict(selection=selection, history={name: summarize(frame) for name, frame in rows.groupby("model")},
                  historyPairedDayBootstrap95=day_bootstrap(rows),
                  historyPayouts=settle_summary(payout), historyPaired=paired(payout), auditJST=audit,
                  t10=settle_summary(t10), t10Paired=paired(t10), freshWinT10=settle_summary(t10[t10.fresh]),
                  t10Days={day: settle_summary(frame) for day, frame in t10.groupby("day")},
                  sources=sources)
    write(output/"results.json", result)
    t10.to_csv(output/"t10.csv", index=False)
    changed_cards(payout).to_csv(output/"history_card_differences.csv", index=False)
    print(json.dumps({k: result[k] for k in ("selection", "historyPayouts", "historyPaired", "t10", "t10Paired")},
                     indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("cache", "artifact", "book", "snapshots", "output"):
        parser.add_argument("--" + option, type=Path, required=True)
    run(**vars(parser.parse_args()))
