from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

# Importing v2 installs the strengthened JRA result fetcher into agg.
import run_forward_aggregate_v2  # noqa: F401
# Install research-only detail enrichment after the v2 fetch hook is in place.
import result_detail_enrichment  # noqa: F401
import aggregate_forward_results as agg


JST = timezone(timedelta(hours=9))
HERE = Path(__file__).resolve().parent
REPO = HERE.parent
RACEDATA_PATH = REPO / "RaceData.json"
RESULTDATA_PATH = REPO / "ResultData.json"
REPORTS_DIR = REPO / "reports"

TARGET_DATE8 = (
    os.environ.get("KEIBAAI_RESULT_DATE", "").strip()
    or datetime.now(JST).strftime("%Y%m%d")
)
DELAY_MINUTES = int(
    os.environ.get("KEIBAAI_RESULT_DELAY_MINUTES", "5").strip() or "5"
)


def finite_or_none(value):
    try:
        x = float(value)
        return x if np.isfinite(x) else None
    except Exception:
        return None


def int_or_none(value):
    x = finite_or_none(value)
    return int(x) if x is not None else None


def wanted_date_text() -> str:
    if len(TARGET_DATE8) != 8 or not TARGET_DATE8.isdigit():
        raise RuntimeError(f"invalid target date: {TARGET_DATE8!r}")
    return f"{TARGET_DATE8[:4]}-{TARGET_DATE8[4:6]}-{TARGET_DATE8[6:8]}"


def already_started(race: dict) -> bool:
    today8 = datetime.now(JST).strftime("%Y%m%d")
    if TARGET_DATE8 < today8:
        return True
    if TARGET_DATE8 > today8:
        return False

    try:
        post = datetime.strptime(
            f"{TARGET_DATE8} {race.get('startTime')}",
            "%Y%m%d %H:%M",
        ).replace(tzinfo=JST)
        return datetime.now(JST) >= post + timedelta(minutes=DELAY_MINUTES)
    except Exception:
        return False


def load_json_list(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def load_predictions() -> list[dict]:
    """Optional display metadata only; never gate result collection on prediction."""
    return [r for r in load_json_list(RACEDATA_PATH)
            if isinstance(r, dict) and r.get("raceDate") == wanted_date_text()]


def fetch_independent_schedule() -> list[dict]:
    # Reuse the existing date-scoped race-list reader; no model/history loaded.
    from live_monitor_dry_run import fetch_schedule
    return fetch_schedule(TARGET_DATE8)


def load_result_schedule() -> list[dict]:
    """Use the date-scoped schedule, even if no RaceData prediction exists."""
    wanted = wanted_date_text()
    rows = {}
    archived = REPORTS_DIR / TARGET_DATE8 / "PaceRecordingSchedule.json"

    def add(row):
        rid = str(row.get("raceID") or "")
        start = str(row.get("startTime") or "")
        if (row.get("raceDate") != wanted or not re.fullmatch(r"\d{12}", rid)
                or rid[:4] != TARGET_DATE8[:4] or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", start)
                or not 1 <= int(rid[-2:]) <= 12
                or row.get("raceNumber") != int(rid[-2:])):
            return
        rows[rid] = row

    if archived.exists():
        try:
            payload = json.loads(archived.read_text(encoding="utf-8"))
            if payload.get("raceDate") == wanted:
                for row in payload.get("races", []):
                    if isinstance(row, dict):
                        add(row)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            print("RESULT_SCHEDULE_ARCHIVE_UNAVAILABLE:", repr(exc))

    try:
        for race in fetch_independent_schedule():
            surface, distance = race.get("surface"), race.get("distance")
            course = f"{surface}{distance}m" if surface and distance else None
            add({"raceDate": wanted, "raceID": race["race_id"],
                 "venue": race["venue"], "raceNumber": race["race_no"],
                 "startTime": race["start_time"], "raceName": race.get("race_name"),
                 "course": course})
    except (Exception, SystemExit) as exc:
        # A schedule service failure must not erase independently known races.
        print("RESULT_SCHEDULE_LIVE_UNAVAILABLE:", repr(exc))
        if not rows:
            raise RuntimeError("No independently verified schedule available") from exc

    # Prediction metadata may fill display-only fields, but may not add races,
    # alter the scheduled identity, or control which horses/results are saved.
    metadata = {r.get("raceID"): r for r in load_predictions()}
    for rid, row in rows.items():
        for field in ("raceName", "course"):
            if not row.get(field) and metadata.get(rid, {}).get(field):
                row[field] = metadata[rid][field]
    return sorted(rows.values(), key=lambda r: (r["startTime"], r["raceID"]))


def race_complete(rows: list[dict]) -> bool:
    if not rows:
        return False
    for row in rows:
        if row.get("finishPosition") is not None:
            continue
        status = str(row.get("resultStatus") or "").strip()
        if status and status not in {"不明", "nan", "None"}:
            continue
        return False
    return True


def complete_official_field(rows: list[dict]) -> bool:
    # Never accept a blank, partial/unranked table, duplicate horse numbers,
    # or an unknown status as a completed result. Do not invent missing rows.
    numbers = [r["number"] for r in rows]
    if not numbers or sorted(numbers) != list(range(1, max(numbers) + 1)):
        return False
    if len(numbers) != len(set(numbers)) or max(numbers) > 18:
        return False
    terminal = {"取消", "出走取消", "除外", "競走除外", "中止", "競走中止", "失格"}
    finishes = []
    for r in rows:
        finish = r["finishPosition"]
        if finish is None:
            if str(r.get("resultStatus") or "").replace(" ", "").replace("　", "") not in terminal:
                return False
        elif not 1 <= finish <= len(rows):
            return False
        else:
            finishes.append(finish)
        if not r["name"] or r["name"].lower() in {"nan", "none"}:
            return False
    return 1 in finishes


def build_result_for_race(race: dict) -> dict | None:
    rid = str(race.get("raceID", "")).zfill(12)
    try:
        d = agg.fetch_result_table(rid)
    except Exception as exc:
        print("RESULT NOT READY:", rid, repr(exc))
        return None

    if ("raceID" not in d or d.empty
            or set(d["raceID"].astype(str)) != {rid}):
        print("RESULT IDENTITY UNVERIFIED:", rid)
        return None
    race_lap = d.attrs.get("raceLap") if hasattr(d, "attrs") else None
    detail_version = int(d.attrs.get("resultDetailVersion", 1)) if hasattr(d, "attrs") else 1

    horses = []
    for _, row in d.sort_values("number").iterrows():
        passing = row.get("passingOrder")
        if passing is not None:
            passing = str(passing).strip()
            if not passing or passing.lower() == "nan":
                passing = None
        horses.append(
            {
                "number": int(row["number"]),
                "name": str(row.get("resultHorseName", "")).strip(),
                "finishPosition": int_or_none(row.get("finish")),
                "resultStatus": str(row.get("resultStatus", "")) or None,
                "finalOdds": finite_or_none(row.get("finalOdds")),
                "popularity": int_or_none(row.get("finalPopularity")),
                "passingOrder": passing,
                "last3F": finite_or_none(row.get("last3F")),
            }
        )

    if not complete_official_field(horses):
        print("RESULT NOT FINAL ENOUGH:", rid)
        return None

    return {
        "raceDate": wanted_date_text(),
        "raceID": rid,
        "venue": race.get("venue"),
        "raceNumber": race.get("raceNumber"),
        "startTime": race.get("startTime"),
        "raceName": race.get("raceName") or "",
        "course": race.get("course") or "",
        "fieldSize": len(horses),
        "resultDetailVersion": max(2, detail_version),
        "resultCollectionSource": "independent_schedule_jra_result",
        "raceLap": race_lap,
        "resultUpdatedAtJST": datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S"),
        "horses": horses,
    }


def write_json(path: Path, data: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


def main() -> None:
    os.environ["KEIBAAI_AGGREGATE_DATE"] = TARGET_DATE8
    agg.TARGET_DATE8 = TARGET_DATE8

    schedule = load_result_schedule()
    if not schedule:
        print("No scheduled races for target date; leave ResultData unchanged.")
        return

    day_path = REPORTS_DIR / TARGET_DATE8 / "ResultData.json"
    existing = load_json_list(day_path)
    if not existing:
        existing = [
            r for r in load_json_list(RESULTDATA_PATH)
            if str(r.get("raceDate", "")) == wanted_date_text()
        ]

    by_race = {
        str(r.get("raceID", "")).zfill(12): r
        for r in existing
        if str(r.get("raceID", "")).strip()
    }

    # Historical result recovery must never replace a newer app result view.
    root_dates = [str(r.get("raceDate") or "") for r in load_json_list(RESULTDATA_PATH)
                  if isinstance(r, dict)]
    publish_root = not root_dates or max(root_dates) <= wanted_date_text()

    eligible = 0
    added_or_refreshed = 0
    waiting = 0

    for race in schedule:
        rid = str(race.get("raceID", "")).zfill(12)
        if not already_started(race):
            continue
        eligible += 1

        # V2 rows are stable. Older complete rows are refreshed once so the
        # passing-position/last-3F research fields can be backfilled safely.
        old = by_race.get(rid)
        if (
            old
            and race_complete(old.get("horses") or [])
            and int(old.get("resultDetailVersion") or 0) >= 2
        ):
            continue

        try:
            built = build_result_for_race(race)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            print("RESULT VALIDATION FAILED:", rid, repr(exc))
            built = None
        if built is None:
            waiting += 1
            continue

        # Persist each receipt outside the checkout before any later work.
        # A failed git push/reset or cancelled downstream research cannot erase it.
        outbox = os.environ.get("KEIBAAI_RESULT_OUTBOX")
        if outbox:
            from result_publication_outbox import stage
            stage(outbox, built)
        by_race[rid] = built
        added_or_refreshed += 1

        # Persist each independently completed race immediately. A later race
        # may take minutes to resolve through JRA's routed result pages;
        # it must not prevent earlier confirmed results from being recoverable.
        partial = sorted(
            by_race.values(),
            key=lambda r: (
                str(r.get("startTime") or ""),
                str(r.get("venue") or ""),
                int(r.get("raceNumber") or 0),
                str(r.get("raceID") or ""),
            ),
        )
        write_json(day_path, partial)
        if publish_root:
            write_json(RESULTDATA_PATH, partial)
        print("COMPLETED_RESULT_PERSISTED:", rid, "total:", len(partial), flush=True)

    output = list(by_race.values())
    output.sort(
        key=lambda r: (
            str(r.get("startTime") or ""),
            str(r.get("venue") or ""),
            int(r.get("raceNumber") or 0),
            str(r.get("raceID") or ""),
        )
    )

    if not output:
        print("No completed results yet; leave ResultData unchanged.")
        return

    write_json(day_path, output)
    if publish_root:
        write_json(RESULTDATA_PATH, output)

    print("target:", TARGET_DATE8)
    print("scheduled result races:", len(schedule))
    print("eligible after delay:", eligible)
    print("published result races:", len(output))
    print("new/refreshed this run:", added_or_refreshed)
    print("still waiting:", waiting)
    print("root:", RESULTDATA_PATH)
    print("day copy:", day_path)


if __name__ == "__main__":
    main()
