"""Exploratory period comparisons of forecasts already frozen before post time.

No model fitting, wagering, or source writes. All groups are scored whether
highlighted or not. A highlight is a research question, never a prediction.
"""
from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256
import json
from statistics import mean

START = date(2026, 12, 19)
PERIOD = timedelta(weeks=12)
BASELINE_END = date(2026, 12, 13)
BASELINE_SHA = "a2b8443c77f868c83b0035ee6963be52456bf902c6104745a72db7d7b6252ba2"
GROUPS = {
    "all": "全対象",
    "small": "13頭以下",
    "large": "14頭以上",
    "open": "市場の最高勝率が30%未満",
    "clear": "市場の最高勝率が30%以上",
    "different": "AIと市場の勝率1位が不一致",
}
AI, MARKET = "existingAI", "marketOnly"
MIN_RACES, MIN_DAYS = 30, 4


def groups(models):
    """Membership depends only on frozen predictions."""
    market = models[MARKET][1]["win"]
    keys = ["all", "small" if len(market) <= 13 else "large",
            "open" if max(market.values()) < 0.30 else "clear"]
    if models[AI][0] != models[MARKET][0]:
        keys.append("different")
    return keys


def describe(rows):
    if not rows:
        return {"races": 0, "days": 0}
    by_day = defaultdict(list)
    returns = {AI: [], MARKET: []}
    for row in rows:
        by_day[row["day"]].append(row["delta"])
        if row["receipt"] is not None:
            for model in returns:
                number = row["models"][model][0]
                returns[model].append(row["receipt"].get(f"{number:02}", 0))
    total = sum(r["delta"] for r in rows)
    loo = [(total - sum(v)) / (len(rows) - len(v)) for v in by_day.values()
           if len(v) < len(rows)]
    # Each settled entry has a stake of 100 yen, hence mean yen equals ROI %.
    return {
        "races": len(rows), "days": len(by_day),
        "deltaBrier": round(total / len(rows), 9),
        "omitOneDayRange": [round(min(loo), 9), round(max(loo), 9)] if loo else None,
        "settled": len(returns[AI]),
        "roiPct": {k: round(mean(v), 2) if v else None for k, v in returns.items()},
        "aiRoiWithoutLargestPayoutPct": (
            round((sum(returns[AI]) - max(returns[AI])) / len(returns[AI]), 2)
            if returns[AI] else None),
    }


def question(table):
    """Rank repeatable weaknesses first. Never rank by a realised payout."""
    candidates = []
    for key, cell in table.items():
        if key == "all" or cell["days"] < MIN_DAYS or cell["races"] < MIN_RACES:
            continue
        low, high = cell["omitOneDayRange"]
        if low > 0 or high < 0:
            candidates.append((low > 0, min(abs(low), abs(high)), key))
    if not candidates:
        return None
    weakness, _, key = max(candidates)
    return {"group": key, "direction": "higher" if weakness else "lower"}


def period(rows, start, end):
    selected = defaultdict(list)
    evidence = []
    late = 0
    for row in rows:
        if row["resultDay"] > end:
            late += 1
            continue
        for key in groups(row["models"]):
            selected[key].append(row)
        evidence.append([row["day"], row["fingerprint"], row["resultDay"], row["finish"][0]])
    table = {key: describe(selected[key]) for key in GROUPS}
    return {
        "start": start, "end": end, "lateResultsExcluded": late,
        "scoreEvidenceSha256": sha256(json.dumps(sorted(evidence)).encode()).hexdigest(),
        "groups": table,
    }


def analyze(rows, audit_day, score):
    """Recompute from one verified snapshot. Later periods cannot rank earlier ones."""
    as_of = date.fromisoformat(audit_day)
    blocks = defaultdict(list)
    gap = 0
    for row in rows:
        day = date.fromisoformat(row["day"])
        if not day <= date.fromisoformat(row["resultDay"]) <= as_of:
            raise ValueError("result outside audit timeline")
        if BASELINE_END < day < START:
            gap += 1
            continue
        index = -1 if day <= BASELINE_END else (day - START) // PERIOD
        winner = row["finish"][:1]
        ai, market = (score(row["models"][m][1]["win"], winner)[0] for m in (AI, MARKET))
        blocks[index].append(dict(row, delta=ai - market))

    prior = period(blocks[-1], None, BASELINE_END.isoformat())
    locked = prior["scoreEvidenceSha256"] == BASELINE_SHA
    report = {"version": "frozen-win-questions-v1", "researchOnly": True, "baselineVerified": locked,
              "promotionAllowed": False, "baseline": prior, "gapRaces": gap, "cycles": []}
    # Show the first question even while waiting for the next audit.
    for i in range(max(0, (as_of - START) // PERIOD) + 1):
        start = START + PERIOD * i
        end = start + PERIOD - timedelta(days=1)
        focus = question(prior["groups"]) if i or locked else None
        current = period(blocks[i], start.isoformat(), end.isoformat())
        current["questionSourceSha256"] = prior["scoreEvidenceSha256"]
        current["focus"] = focus
        current["auditPastEnd"] = as_of > end
        current["comparison"] = "no_question"
        if focus:
            cell = current["groups"][focus["group"]]
            if not current["auditPastEnd"] or cell["days"] < 20 or cell["races"] < MIN_RACES:
                current["comparison"] = "insufficient"
            else:
                delta = cell["deltaBrier"]
                same = (delta > 0) == (focus["direction"] == "higher")
                current["comparison"] = "tie" if delta == 0 else "same" if same else "opposite"
        report["cycles"].append(current)
        prior = current
    return report


def render(report):
    cycles = report["cycles"]
    previous = cycles[-2] if len(cycles) > 1 else report["baseline"]
    current = cycles[-1]
    lines = ["", "## 次の研究課題と追跡状況", "",
             f'対象期間 {current["start"]} 〜 {current["end"]}（日本時間）']
    focus = current["focus"]
    if not report["baselineVerified"]:
        lines.append("初期111件の予測または結果の照合に失敗。初回の仮説判定を保留します。")
    if focus:
        key = focus["group"]
        direction = "大きい" if focus["direction"] == "higher" else "小さい"
        cell = previous["groups"][key]
        lines += ["", f'**「{GROUPS[key]}」の条件で、現行AIの勝率予測の誤差が市場より'
                  f'{direction}傾向が続くか。**',
                  f'前期間は{cell["races"]}レース、{cell["days"]}開催日。'
                  f'Brier差は {cell["deltaBrier"]:+.7f}。']
        if cell["settled"]:
            lines.append(f'同条件の前期間の単勝回収率は精算済み{cell["settled"]}件で'
                         f'AI {cell["roiPct"][AI]:.2f}%、市場 {cell["roiPct"][MARKET]:.2f}%。')
    elif report["baselineVerified"] or len(cycles) > 1:
        lines.append("前期間に日別の安定性と件数の条件を満たす仮説なし。全条件の追跡を継続。")
    if current["lateResultsExcluded"]:
        lines.append(f'対象期間後に更新された結果 {current["lateResultsExcluded"]}件を除外。')
    lines += ["", "Brier差は現行AIから市場を引いた値。負ならAIの誤差が小さい。条件は重複します。",
              "", "|条件|前期間の件数|前期間の差|今回の件数|今回の差|今回の精算数|単勝回収率 AI / 市場|",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for key, label in GROUPS.items():
        left, right = (p["groups"][key] for p in (previous, current))
        before = f'{left["deltaBrier"]:+.7f}' if left["races"] else "—"
        after = f'{right["deltaBrier"]:+.7f}' if right["races"] else "—"
        paid = right.get("settled", 0)
        roi = " / ".join(f'{right["roiPct"][m]:.2f}%' for m in (AI, MARKET)) if paid else "—"
        lines.append(f'|{label}|{left["races"]}|{before}|{right["races"]}|{after}|{paid}|{roi}|')
    lines += ["", "期間終了後、対象条件が20開催日・30件に達した場合のみ、差の方向を比較します。"
              "探索的な集計のため、利益の証明や自動昇格には使いません。"]
    if len(cycles) > 1:
        labels = {"same": "同方向", "opposite": "逆方向", "tie": "同値",
                  "insufficient": "標本不足", "no_question": "仮説なし"}
        previous_key = previous["focus"]["group"] if previous["focus"] else "all"
        lines.append(f'直近の終了期間（{previous["start"]} 〜 {previous["end"]}）の'
                     f'「{GROUPS[previous_key]}」の比較結果は「{labels[previous["comparison"]]}」。'
                     f'期間後の結果更新による除外は{previous["lateResultsExcluded"]}件。')
    return lines
