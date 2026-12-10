"""Parse JRA's 2025+ tabular track PDFs and evaluate added inputs on later races."""
from __future__ import annotations

import argparse
from datetime import date, time
import hashlib
import json
from pathlib import Path
import re
import subprocess
import unicodedata
from urllib.request import urlopen

from horse_profile_runtime import JRA_VENUE_MAP

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "https://own.jra.jp/keiba/baba/archive/"
VENUES = ("sapporo", "hakodate", "fukushima", "niigata", "tokyo",
          "nakayama", "chukyo", "kyoto", "hanshin", "kokura")
FLOAT = r"\d+(?:\.\d+)?"
CLOCK = r"\d{1,2}:\d{2}"
ROW = re.compile(
    rf"^\s*第\s*(\d+)日\s+(\d+)月\s*(\d+)日\s+([月火水木金土日])曜日\s+"
    rf"([A-D])\s+({CLOCK})\s+({FLOAT})\s+({CLOCK})\s+"
    rf"({FLOAT})\s+({FLOAT})\s+({FLOAT})\s+({FLOAT})\s*$"
)
TRACK_COLUMNS = (
    "turfCushion", "turfFinishMoisture", "turfCornerMoisture",
    "dirtFinishMoisture", "dirtCornerMoisture",
)


def parse_layout(text: str, year: int, venue: str, meeting: int):
    text = unicodedata.normalize("NFKC", text)
    code = f"{VENUES.index(venue) + 1:02d}"
    title = rf"{year}年\s*第\s*{meeting}回\s*{JRA_VENUE_MAP[code]}競馬"
    if not re.search(title, text) or "測定時刻" not in text or "使用コース" not in text:
        raise ValueError("unknown layout or wrong meeting header")
    rows = []
    for line in text.splitlines():
        if not re.match(r"^\s*第\s*\d+日\s+\d+月", line):
            continue
        match = ROW.fullmatch(line)
        if match is None:
            raise ValueError(f"cannot parse meeting row: {line.strip()}")
        day_no, month, day_no_of_month, weekday, course, cush_clock, cushion, moisture_clock, *values = match.groups()
        day = date(year, int(month), int(day_no_of_month))
        if "月火水木金土日"[day.weekday()] != weekday:
            raise ValueError(f"weekday differs: {day}")
        numbers = [float(value) for value in [cushion, *values]]
        if not 0 < numbers[0] <= 20 or not all(0 <= v <= 100 for v in numbers[1:]):
            raise ValueError("track measurement out of range")
        rows.append(dict(day=day.isoformat(), venueCode=code, venue=JRA_VENUE_MAP[code],
                         meeting=meeting, meetingDay=int(day_no), turfRail=course,
                         cushionMeasured=time.fromisoformat(cush_clock.zfill(5)).strftime("%H:%M"),
                         moistureMeasured=time.fromisoformat(moisture_clock.zfill(5)).strftime("%H:%M"),
                         **dict(zip(TRACK_COLUMNS, numbers, strict=True))))
    if not rows or len({(r["day"], r["meetingDay"]) for r in rows}) != len(rows):
        raise ValueError("empty or duplicate measurement rows")
    return rows


def download(pdfs):
    from bs4 import BeautifulSoup

    pdfs.mkdir(parents=True, exist_ok=True)
    for year in (2025, 2026):
        with urlopen(f"{ARCHIVE}{year}.html", timeout=20) as response:
            soup = BeautifulSoup(response.read(), "html.parser")
        prefix = f"/keiba/baba/archive/{year}pdf/"
        names = sorted({link["href"].removeprefix(prefix) for link in soup.select("a[href]")
                        if re.fullmatch(re.escape(prefix) + r"[a-z]+\d\d\.pdf", link["href"])})
        if not names:
            raise ValueError(f"no meeting PDFs listed for {year}")
        for name in names:
            path = pdfs / f"{year}-{name}"
            if path.is_file() and path.read_bytes().startswith(b"%PDF-"):
                continue
            with urlopen(f"{ARCHIVE}{year}pdf/{name}", timeout=20) as response:
                raw = response.read()
            if not raw.startswith(b"%PDF-"):
                raise ValueError(f"expected PDF for {year} {name}")
            temp = path.with_suffix(".tmp")
            temp.write_bytes(raw)
            temp.replace(path)


def build(pdfs, output):
    import pandas as pd

    rows, rejected = [], {}
    paths = sorted(pdfs.glob("*.pdf"))
    for path in paths:
        match = re.fullmatch(r"(202[56])-([a-z]+)(\d\d)", path.stem)
        if match is None:
            continue
        year, venue, meeting = match.groups()
        try:
            raw = path.read_bytes()
            result = subprocess.run(["pdftotext", "-layout", "-", "-"], input=raw,
                                    capture_output=True, check=True)
            parsed = parse_layout(result.stdout.decode(), int(year), venue, int(meeting))
        except (ValueError, subprocess.CalledProcessError) as exc:
            rejected[path.name] = str(exc)
            continue
        source = f"{ARCHIVE}{year}pdf/{venue}{meeting}.pdf"
        sha = hashlib.sha256(raw).hexdigest()
        rows.extend(dict(row, sourceURL=source, sourceSHA256=sha) for row in parsed)
    frame = pd.DataFrame(rows)
    if frame.empty or frame.duplicated(["day", "venueCode"]).any():
        raise ValueError("empty archive or multiple measurements for the same venue/date")
    frame.sort_values(["day", "venueCode"]).to_csv(output, index=False)
    return {"parsedPdfs": int(frame.sourceURL.nunique()), "venueDays": len(frame), "rejected": rejected}


def compare(history_path, measurements):
    import lightgbm as lgb
    import numpy as np
    import pandas as pd

    from feature_engine import ALLF, add_features, add_rating

    history = pd.read_parquet(history_path)
    history = history.sort_values(["日付", "レースID", "馬番"]).reset_index(drop=True)
    if history.duplicated(["レースID", "馬番"]).any():
        raise ValueError("duplicate horse in history")
    # Use a past-only imputation constant so the feature engine's global median
    # cannot incorporate future weights.
    weight_missing = history["馬体重"].isna()
    prior = history.loc[history["日付"].dt.year.lt(2025), "馬体重"].median()
    history["馬体重"] = history["馬体重"].fillna(prior)
    feat = add_features(add_rating(history))
    feat["weightMissing"] = weight_missing
    fields = feat["レースID"].str
    feat["venueCode"] = fields[4:6]
    feat["meeting"] = fields[6:8].astype(int)
    feat["meetingDay"] = fields[8:10].astype(int)
    feat["day"] = feat["日付"].dt.strftime("%Y-%m-%d")
    table = pd.read_csv(measurements, dtype={"venueCode": str})
    table["railCode"] = table.turfRail.map({"A": 0, "B": 1, "C": 2, "D": 3})
    recent = feat.loc[feat["日付"].dt.year.between(2025, 2026)]
    common = recent.merge(table, on=["day", "venueCode", "meeting", "meetingDay"],
                          how="inner", validate="many_to_one").copy()
    # Both arms use the exact same finite, eligible runner rows.
    common = common.loc[common["対象"] & common["着順"].notna()].copy()
    groups = common.groupby("レースID")
    clean = groups["レースID"].transform("size").eq(common["頭数"]) & groups["複勝"].transform("sum").eq(3)
    common = common.loc[clean].copy()
    common["venueNumber"] = common.venueCode.astype(int)
    common["isDirt"] = common["芝ダ"].eq("ダ")
    common["distanceM"] = common["距離"]
    common["courseMoistureFinish"] = np.where(common.isDirt, common.dirtFinishMoisture, common.turfFinishMoisture)
    common["courseMoistureCorner"] = np.where(common.isDirt, common.dirtCornerMoisture, common.turfCornerMoisture)
    common.loc[common.isDirt, ["turfCushion", "railCode"]] = np.nan
    base = ALLF + ["venueNumber", "isDirt", "distanceM"]
    more = base + ["turfCushion", "railCode", "courseMoistureFinish", "courseMoistureCorner"]
    train = common.loc[common["日付"].dt.year.eq(2025)]
    test = common.loc[common["日付"].dt.year.eq(2026)].copy()
    if train.empty or test.empty:
        raise ValueError("require separate 2025 and 2026 cohorts")
    args = dict(n_estimators=180, max_depth=4, learning_rate=.03, min_child_samples=100,
                reg_lambda=10, verbosity=-1, n_jobs=2, random_state=20261210)
    for name, names in [("baseline", base), ("measurements", more)]:
        model = lgb.LGBMClassifier(**args)
        model.fit(train[names], train["複勝"])
        test[name] = model.predict_proba(test[names])[:, 1]
        if name == "baseline":
            debut = test.loc[test["クラス"].eq("新馬") & ~test.weightMissing].copy()
            debut["normal"] = model.predict_proba(debut[names])[:, 1]
            # Replay the all-debutant omission observed in pre-race archives.
            debut["馬体重f"] = prior
            debut["omitted"] = model.predict_proba(debut[names])[:, 1]
    metrics = {}
    cohorts = {"all": test, "longshots": test.loc[test["人気"].ge(6) & test["単勝オッズ"].ge(10)],
               "Tokyo": test.loc[test.venueCode.eq("05")]}
    for label, group in cohorts.items():
        losses = pd.DataFrame({"race": group["レースID"], "day": group.day})
        for name in ("baseline", "measurements"):
            p = group[name].clip(1e-12, 1 - 1e-12)
            y = group["複勝"]
            losses[name + "Brier"] = (p - y)**2
            losses[name + "LogLoss"] = -y*np.log(p) - (1-y)*np.log1p(-p)
        scores = losses.groupby(["day", "race"]).mean()
        delta = scores.measurementsBrier - scores.baselineBrier
        by_day = delta.groupby(level="day").agg(["sum", "size"])
        ci = None
        if len(by_day) >= 20:
            take = np.random.default_rng(20261210).integers(len(by_day), size=(3000, len(by_day)))
            draws = by_day["sum"].to_numpy()[take].sum(axis=1) / by_day["size"].to_numpy()[take].sum(axis=1)
            ci = np.quantile(draws, [.025, .975]).tolist()
        metrics[label] = dict(races=len(scores), raceDays=len(by_day), horses=len(group),
                              **scores.mean().to_dict(), pairedBrierDelta=float(delta.mean()), delta95=ci)
    debut_scores = pd.DataFrame({"race": debut["レースID"], "day": debut.day})
    for method in ("normal", "omitted"):
        debut_scores[method] = (debut[method] - debut["複勝"])**2
    debut_by_race = debut_scores.groupby(["day", "race"]).mean()
    debut_replay = dict(races=len(debut_by_race), horses=len(debut),
                        observedWeightBrier=debut_by_race.normal.mean(),
                        omittedWeightBrier=debut_by_race.omitted.mean())
    return dict(historySha256=hashlib.sha256(history_path.read_bytes()).hexdigest(),
                trainRaces=train["レースID"].nunique(), eligibleHistoryRaces=recent["レースID"].nunique(),
                firstTestDate=test.day.min(), lastTestDate=test.day.max(), metrics=metrics, debutWeightReplay=debut_replay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdfs", type=Path, required=True)
    parser.add_argument("--download", action="store_true", help="fetch PDFs listed in the official archive")
    parser.add_argument("--history", type=Path, default=ROOT/"production/production_history.parquet")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.download:
        download(args.pdfs)
    args.output.mkdir(parents=True, exist_ok=True)
    table = args.output / "measurements_2025_2026.csv"
    archive = build(args.pdfs, table)
    report = dict(archive=archive, retrospectiveClosingOdds=True, publicationTimesVerified=False,
                  result=compare(args.history, table))
    (args.output/"track_comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
