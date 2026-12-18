"""Render the verified comparison in a separate Actions artifact directory."""
import json
from pathlib import Path
import sys

from frozen_market_diagnostic import ROOT, evaluate, read
from frozen_market_research import render


def summary(report):
    counts = report["upstream"]
    lines = [
        "# KeibaAI 発走前の固定予測比較（JRA公式の単勝オッズ使用分）",
        f'監査日時 {report["auditAt"]} ／ 対象コミット `{report["commit"]}`',
        "",
        f'保存 {counts["frozenSnapshots"]}件、照合 {counts["pairedAuditedRaces"]}件、'
        f'未照合・結果待ち {counts["notAuditedOrNotSettled"]}件、'
        f'結果除外 {counts["resultExcluded"]}件。'
        f'監査全体の品質指摘 {report["auditIssues"]}件。',
        "",
        "研究専用。監査が更新されるまでは同じデータを再集計します。"
        "勝率1位の単勝を各100円で比較し、未精算分を回収率から除きます。"
        "Brierは小さいほど良好です。",
    ]
    for title, group in (("2026年12月14日以降", report["followUp"]), ("全期間", report)):
        excluded = group["exclusions"]
        lines.extend(["", f"## {title}", "",
                      f'{group["races"]}レース、{len(group["days"])}開催日、'
                      f'払戻未確認 {group["missingPayouts"]}件。',
                      f'照合済みのうち対象外は鮮度証拠なし {excluded.get("missingFreshness", 0)}件、'
                      f'netkeiba取得分 {excluded.get("netkeibaOutsideJraCohort", 0)}件。'])
        if not group["races"]:
            lines.append("JRA公式の対象データ待ち。")
            continue
        lines.extend(["", "|方式|勝利Brier|2着内Brier|3着内Brier|的中数|回収率|",
                      "|---|---:|---:|---:|---:|---:|"])
        for name, model in group["models"].items():
            scores = "|".join(f'{model["events"][event]["brier"]:.6f}'
                              for event in ("win", "top2", "top3"))
            roi = model["roiPct"]
            label = "未精算" if roi is None else f"{roi:.2f}%"
            lines.append(f'|{name}|{scores}|{model["hits"]}|{label}|')
    if "research" in report:
        lines.extend(render(report["research"]))
    return "\n".join(lines) + "\n"


def main(output, commit):
    if output.resolve().is_relative_to(ROOT):
        raise ValueError("output must be outside checkout")
    report = evaluate(ROOT, read(ROOT / "AlignedPortfolioReview.json"))
    report["commit"] = commit
    output.mkdir()
    (output / "summary.md").write_text(summary(report), encoding="utf-8")
    (output / "diagnostic.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
