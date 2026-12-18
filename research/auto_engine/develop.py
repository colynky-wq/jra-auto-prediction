"""Bounded, research-only development of win models from previous starts.

Run from a clean checkout. The experiment is scheduled by week, never by
holdout performance. No production model, T-10 archive or ticket is written.
"""
import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "production"))
from feature_engine import add_features, add_rating
from train_no_current_odds_challenger import FEATURES, PARAMS, normalized_win, verify_features

HISTORY = ROOT / "production/production_history.parquet"
VERSION = "prior-form-v1"
FIRST_MONDAY = date(2026, 12, 14)
# Different pairs of recent and longer form windows, fixed before evaluation.
WINDOWS = tuple((short, long) for long in range(4, 13) for short in range(2, min(long, 9)))
SIGNALS = ("finish", "margin", "closing", "early", "surprise")
COLUMNS = ["日付", "レースID", "馬番", "馬キー", "年齢", "斤量", "騎手", "調教師",
           "着順", "人気", "出典", "芝ダ", "距離", "クラス", "障害", "馬体重",
           "増減", "タイム秒", "上がり3F", "初角", "頭数"]
ROUNDS = 250
TRAIN_PARAMS = dict(PARAMS, feature_fraction=1.0)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def experiment(day):
    week = (day - FIRST_MONDAY).days // 7
    require(week >= 0, "date before development protocol")
    return week, WINDOWS[week % len(WINDOWS)]


def prior_features(d, windows):
    """Shift each horse before aggregating, then compare with today's entrants."""
    horse = d["馬キー"]
    previous = pd.DataFrame({
        "finish": d["着順率"],
        "margin": d["勝ち馬との秒差"].clip(0, 5),
        "closing": d["上がり差"].clip(0, 3),
        "early": d["初角率"],
        "surprise": (d["人気"] - d["着順"]) / d["頭数"],
    }).groupby(horse, sort=False).shift(1)
    # Subtract only prefix sums of already shifted observations.
    total = previous.fillna(0).groupby(horse, sort=False).cumsum()
    counts = previous.notna().astype(int).groupby(horse, sort=False).cumsum()

    def trailing(n):
        sums = total - total.groupby(horse, sort=False).shift(n, fill_value=0)
        size = counts - counts.groupby(horse, sort=False).shift(n, fill_value=0)
        return (sums / size.where(size > 0)).round(7)

    short, long = map(trailing, windows)
    # Only assign ranks to observed values. Preserve missing histories for LightGBM.
    rank = short.groupby(d["レースID"], sort=False).rank(pct=True, method="average")
    return pd.concat([short.add_prefix("recent_"), (short - long).add_prefix("trend_"),
                      rank.add_prefix("field_")], axis=1).astype("float32")


def build_frame(history, windows):
    d = history[COLUMNS].sort_values(["日付", "レースID", "馬番"]).reset_index(drop=True)
    day = d["日付"]
    require(day.notna().all() and day.eq(day.dt.normalize()).all()
            and day.dt.year.between(2014, 2025).all(), "unexpected history date")
    require(not d[["馬キー", "レースID", "馬番"]].isna().any().any()
            and not d.duplicated(["レースID", "馬番"]).any()
            and not d.duplicated(["日付", "馬キー"]).any(), "ambiguous horse or race identity")
    require(d.groupby("レースID")["日付"].nunique().eq(1).all(), "race spans days")
    # Avoid the shared engine's full-frame median and its market-dependent
    # eligibility filter. The database's odds column is never read.
    d["馬体重"] = d["馬体重"].fillna(470.0)
    d["単勝オッズ"] = 1.0
    popularity = d["人気"].copy()
    d["人気"] = popularity.fillna(8)
    d = add_features(add_rating(d))
    d["人気"] = popularity
    generated = prior_features(d, windows)
    # Drop ambiguous races as units after feature construction. Do not remove
    # individual nonfinishers and then renormalize the probabilities.
    race = d.groupby("レースID", sort=False)
    size = race["馬番"].transform("size")
    complete = (~d["障害"] & d["着順"].between(1, size) & d["頭数"].eq(size)
                & size.ge(3)).groupby(d["レースID"]).transform("all")
    keep = complete & race["勝ち"].transform("sum").eq(1)
    columns = ["日付", "レースID", "馬番", "勝ち", "頭数"]
    base = verify_features(d.loc[keep])
    out = pd.concat([d.loc[keep, columns], base, generated.loc[keep]], axis=1)
    require(not np.isinf(out[generated.columns].to_numpy()).any(), "infinite generated feature")
    return out.reset_index(drop=True), int(d["レースID"].nunique() - out["レースID"].nunique())


def recipes(frame):
    trends = [prefix + key for prefix in ("recent_", "trend_") for key in SIGNALS]
    relative = ["field_" + key for key in SIGNALS]
    base = list(FEATURES)
    require(frame.columns.is_unique and set(base + trends + relative) <= set(frame),
            "feature schema changed")
    return {"control": base, "form": base + trends, "field": base + relative,
            "combined": base + trends + relative}


def train(frame, names, rounds=ROUNDS):
    require(frame["日付"].dt.year.le(2023).all(), "training cutoff violation")
    require(names in recipes(frame).values(), "unregistered features")
    dataset = lgb.Dataset(frame[names], label=frame["勝ち"], feature_name=names)
    return lgb.train(TRAIN_PARAMS, dataset, num_boost_round=rounds)


def predict(model, frame):
    names = model.feature_name()
    require(names in recipes(frame).values(), "unknown model schema")
    raw = model.predict(frame[names], validate_features=True, num_threads=2)
    return normalized_win(raw, frame["レースID"])


def metrics(frame, probabilities):
    require(len(frame) == len(probabilities) > 0, "empty evaluation")
    race = frame["レースID"]
    p = pd.Series(probabilities, index=frame.index)
    require(p.between(0, 1).all() and np.allclose(p.groupby(race).sum(), 1),
            "invalid probability distribution")
    actual = frame["勝ち"]
    require(actual.groupby(race).sum().eq(1).all(), "ambiguous win label")
    # Frame is sorted by horse number, so idxmax resolves ties deterministically.
    top = p.groupby(race).idxmax()
    loss = (p - actual).pow(2).groupby(race).mean()
    return {"races": len(top), "hits": int(actual.loc[top].sum()),
            "brier": float(loss.mean()),
            "winnerLogLoss": float(-np.log(p[actual.eq(1)].clip(lower=1e-15)).mean())}


def develop(frame, rounds=ROUNDS):
    require(frame["日付"].dt.year.le(2024).all(), "holdout entered selection")
    train_set = frame[frame["日付"].dt.year <= 2023]
    validation = frame[frame["日付"].dt.year == 2024]
    require(len(train_set) and len(validation), "missing development period")
    models, scores = {}, {}
    for key, names in recipes(frame).items():
        model = train(train_set, names, rounds)
        scores[key] = metrics(validation, predict(model, validation))
        models[key] = model.model_to_string().encode()
        print("2024", key, scores[key], flush=True)
    # Control stays independent. Even an inferior challenger is reported.
    pick = min((k for k in scores if k != "control"),
               key=lambda k: (scores[k]["brier"], scores[k]["winnerLogLoss"], k))
    return pick, scores, models


def load_frame(end, windows):
    history = pd.read_parquet(HISTORY, columns=COLUMNS,
                              filters=[("日付", "<", pd.Timestamp(end))])
    return build_frame(history, windows)


def evaluate(frame, models, pick):
    require(frame["日付"].dt.year.eq(2025).all(), "unexpected holdout")
    stats = {}
    for key in ("control", pick):
        model = lgb.Booster(model_str=models[key].decode())
        probs = predict(model, frame)
        for group, mask in (("all", frame["頭数"] > 0), ("small", frame["頭数"] <= 13),
                            ("large", frame["頭数"] >= 14)):
            stats.setdefault(group, {})[key] = metrics(frame[mask], probs[mask.to_numpy()])
    return stats


def paired_days(frame, models, pick):
    """Bootstrap whole racing days, preserving equal-race weights."""
    pair = {}
    for key in ("control", pick):
        p = predict(lgb.Booster(model_str=models[key].decode()), frame)
        pair[key] = (frame["勝ち"] - p).pow(2)
    delta = (pair[pick] - pair["control"]).groupby([frame["日付"], frame["レースID"]]).mean()
    daily = delta.groupby(level=0).agg(["sum", "size"])
    interval = None
    if len(daily) >= 20:
        ix = np.random.default_rng(20261218).integers(0, len(daily), (2000, len(daily)))
        draws = daily["sum"].to_numpy()[ix].sum(1) / daily["size"].to_numpy()[ix].sum(1)
        interval = np.quantile(draws, [0.025, 0.975]).tolist()
    return {"days": len(daily), "deltaBrier": float(delta.mean()),
            "dayBootstrap95": interval}


def summary(report):
    pick = report["selected"]
    w = report["windows"]
    lines = ["# 研究用の単勝モデル開発", "",
             f'第{report["week"]+1}週。直近{w[0]}走と{w[1]}走の履歴から特徴量を作成。',
             "学習は2023年まで。対象レースのオッズと人気は不使用。Brierは小さいほど良好。",
             "", "|2024年の比較|レース数|勝率Brier|1位指名の勝率|",
             "|---|---:|---:|---:|"]
    for key, scores in report["validation2024"].items():
        lines.append(f'|{key}|{scores["races"]}|{scores["brier"]:.7f}|'
                     f'{scores["hits"]/scores["races"]:.2%}|')
    lines += ["", f"2024年の3候補から **{pick}** を選び、対照モデルと2025年の同じレースで比較。",
              "", "|2025年の過去検証|件数|対照Brier|候補Brier|対照の的中数|候補の的中数|",
              "|---|---:|---:|---:|---:|---:|"]
    for group, label in (("all", "全対象"), ("small", "13頭以下"), ("large", "14頭以上")):
        pair = report["historical2025"][group]
        a, b = pair["control"], pair[pick]
        lines.append(f'|{label}|{a["races"]}|{a["brier"]:.7f}|{b["brier"]:.7f}|'
                     f'{a["hits"]}|{b["hits"]}|')
    diff = report["paired2025"]
    lines += ["", f'候補−対照のBrier差 {diff["deltaBrier"]:+.7f}（{diff["days"]}開催日）。']
    if diff["dayBootstrap95"]:
        lo, hi = diff["dayBootstrap95"]
        lines.append(f'開催日単位の再標本化による参考95%区間 [{lo:+.7f}, {hi:+.7f}]。')
    lines += ["", f'障害・頭数不一致・着順不明・1着同着などで2025年は{report["excluded2025Races"]}レースを除外。',
              "対照は同じデータで再学習した研究用モデル。2025年は繰り返し参照するため探索用。"
              "本番AIとの優劣、発走前検証の実績、回収率の改善は判定できません。自動昇格・購入はありません。"]
    return "\n".join(lines) + "\n"


def run(output, day):
    output = output.resolve()
    require(not output.is_relative_to(ROOT) and not output.exists(), "need new external directory")
    week, windows = experiment(day)
    history_hash = sha(HISTORY.read_bytes())
    print(VERSION, week, windows, flush=True)
    frame, dropped = load_frame("2025-01-01", windows)
    counts = frame.groupby(frame["日付"].dt.year)["レースID"].nunique()
    require(set(counts.index) == set(range(2014, 2025)) and counts.min() >= 2000,
            "insufficient development data")
    pick, scores, models = develop(frame)
    del frame
    # Bind the selection to serialized bytes BEFORE loading any 2025 rows.
    lock = {"selected": pick, "validation2024": scores,
            "models": {k: sha(v) for k, v in models.items()}, "windows": windows,
            "trainParams": TRAIN_PARAMS, "rounds": ROUNDS, "version": VERSION}
    digest = sha(json.dumps(lock, sort_keys=True, allow_nan=False).encode())
    print("SELECTION_LOCKED", pick, digest, flush=True)
    full, all_dropped = load_frame("2026-01-01", windows)
    held = full.loc[full["日付"].dt.year.eq(2025)].reset_index(drop=True)
    del full
    require(held["レースID"].nunique() >= 2000, "insufficient 2025 data")
    require(history_hash == sha(HISTORY.read_bytes()), "historical source changed during run")
    report = dict(lock, week=week, experimentDateJST=day.isoformat(), selectionSha256=digest,
                  researchOnly=True, autoBetEnabled=False, promotionAllowed=False,
                  trainThrough=2023, selectionYear=2024, historicalTestYear=2025,
                  trainingRaces=int(counts.loc[:2023].sum()),
                  sourceHistorySha256=history_hash, developmentRaces=counts.to_dict(),
                  excludedDevelopmentRaces=dropped, excluded2025Races=all_dropped - dropped,
                  sourceCodeSha256={p.name: sha(p.read_bytes()) for p in (
                      Path(__file__), ROOT / "production/feature_engine.py",
                      ROOT / "production/train_no_current_odds_challenger.py")},
                  historical2025=evaluate(held, models, pick),
                  paired2025=paired_days(held, models, pick))
    output.mkdir()
    for key, raw in models.items():
        (output / (key + ".txt")).write_bytes(raw)
    (output / "metrics.json").write_text(json.dumps(report, allow_nan=False, indent=2) + "\n",
                                        encoding="utf-8")
    text = summary(report)
    (output / "summary.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--date", type=date.fromisoformat,
                        default=datetime.now(timezone(timedelta(hours=9))).date())
    args = parser.parse_args()
    run(args.output, args.date)
