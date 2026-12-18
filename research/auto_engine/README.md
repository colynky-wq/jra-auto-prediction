# KeibaAI auto research engine v1

Read-only reporting layer, not a predictor or purchase engine. Existing capture,
audit, H1–H4, candidate validation, and production workflows remain unchanged.

- Every run reads two JSON files from one immutable git commit, records SHA-256,
  checks audit status, identity, counts and settlement reconciliation.
- Fixed hypotheses are consumed from the existing daily report, never recomputed
  over incomplete cohorts. Matched-subset summaries are exploratory only.
- Reports include ROI concentration, date/plan breakdown and reference-ticket
  probability calibration. No fitting, ticket ranking, or changes to thresholds.
- Invalid or mismatched inputs fail; no fabricated results or silent fallback.
- Output is an Actions artifact and job summary, not a commit to main.
- CI runs on this research branch and PR. Weekly schedule runs only after merge.
- Existing Space/automation integration may read the published report artifact;
  this PR does not change either task or Space.

Run: python research/auto_engine/auto_research_engine.py --output /tmp/keibaai-unique-output

Future work: register new statistical research separately with frozen data,
evaluation protocol, and an independent holdout; require human review before
activation. No auto-promotion or betting.

## 毎週の研究用モデル開発

[既存の週次ワークフロー](https://github.com/colynky-wq/jra-auto-prediction/actions/workflows/keibaai-auto-research-engine.yml)の `develop` ジョブが、毎週月曜21時45分（日本時間、実行遅延あり）と手動起動時に研究用LightGBMを学習する。プルリクエスト時は合成データによるテストのみ。上記の既存集計とは別のジョブで動き、正式検証の保留や昇格条件を解除しない。

- 対照は今回と同じ履歴・対象・設定で学習する36特徴量のモデル。現行の本番モデルとの直接比較は行わない。
- 馬ごとに日付順に1走ずらし、着順率、勝ち馬との秒差、上がり差、初角位置、人気と着順の差を使う。過去の出走履歴がなければ生成値は欠損のまま渡す。同じ馬の同日複数行は拒否する。
- `form` は短期平均と短期・長期平均の差を追加する。`field` は過去の短期平均の出走馬間順位を追加する。`combined` はすべてを使用する。
- 2026年12月14日の週を起点とし、長期4〜12走、短期2〜8走で短期が長期より短い48組を長期・短期の順で巡回する。第1週は2走と4走、第2週は3走と4走。同じ週の再実行は同じ組。48週後は再び先頭に戻る。新たな種類の特徴量やコードは人がレビューして追加する。
- 対象レースの単勝オッズは読み込まない。共通の特徴量処理では、オッズ列を一定値にし、人気の欠損が対象選別に影響しないようにする。市場ロジットは入力から外す。馬体重欠損には全期間の中央値を使わず470kgを使用する。
- 学習は2014〜2023年、候補選択は2024年のレース等重みの勝利Brier最小、同点なら勝ち馬対数損失、次に候補名順。3候補のうち1つを必ず比較する。対照より悪い候補が選ばれることもある。選択とモデルのハッシュを出力してから2025年を読み込み、保存したバイト列から復元して対照と比較する。2026年以降は使わない。
- 障害、出走頭数の不整合、欠けた着順、勝ち馬を一意に特定できないレースは丸ごと除外する。過去の完走レースへの偏りがある。1位の同率は小さい馬番を優先する。確率はレース単位に正規化し、全体・13頭以下・14頭以上で集計する。開催日を単位とする2,000回の再標本化で全体の差の参考区間を求める。
- 2025年は毎週繰り返し見る過去データ。週ごとの最良値を独立した証明に使わない。事前保存した将来のレースによる別検証が必要。結果からモデルの自動昇格、賭け金変更、購入、記録の再作成は行わない。
- 成果物 `win-development-実行ID-試行番号` は4つのモデル、`metrics.json`、`summary.md` を30日間保管する。権限は `contents: read`。本番ファイルを置き換えず、モデルをリポジトリにコミットしない。OpenAI APIは使用しない。

Python 3.13と `production/requirements.txt` の依存関係を準備し、リポジトリ直下で以下を実行する。出力先はリポジトリ外の未作成ディレクトリに限定する。日付を省略すると現在の日本時間から実験を選ぶ。

```bash
export OMP_NUM_THREADS=2
python -B research/auto_engine/test_develop.py -v
python -B research/auto_engine/develop.py --date 2026-12-18 --output "$(mktemp -d)/models"
```
