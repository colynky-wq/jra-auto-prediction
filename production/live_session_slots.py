#!/usr/bin/env python3
"""Fail-closed JST session windows for serialized live GitHub Actions runners.

This policy controls *when a monitor may start*, not what makes a formal
capture eligible. All T-10 window/source checks remain in the existing live
capture code. A queued/delayed runner must never occupy a later race phase.
No network calls, prediction replay, model tuning, or race-data writes.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import math
import os
from pathlib import Path
import time

JST = timezone(timedelta(hours=9))
# 2026-11-22: an actual gap from 10:35 to 10:59 JST caused two missed
# early race captures. GitHub cron runs queued for hours cannot be relied upon
# to start on a strict handoff minute. Allow any *already running* live session
# to continue until the day's final 17:30 cutoff, subject to the 335-minute
# per-worker cap and the one-writer concurrency lock.
#
# Expanding a worker's runtime does not authorize retroactive T-10 evidence:
# the existing live capture timestamp validation remains unchanged.
# Date-constrained Tuesday backups: exact UTC expressions from the workflow.
# Reject a stale queued run or a yearly recurrence outside its 2027 JST date.
SPECIAL_SCHEDULE_DATES = {
    "5 18 4 1 *": "20270105",
    "15 20 4 1 *": "20270105",
    "15 21 4 1 *": "20270105",
    "15 23 4 1 *": "20270105",
    "7,22,37,52 22-23 4 1 *": "20270105",
    "7,22,37,52 0-7 5 1 *": "20270105",
    "5 18 27 12 *": "20271228",
    "15 20 27 12 *": "20271228",
    "15 21 27 12 *": "20271228",
    "15 23 27 12 *": "20271228",
    "7,22,37,52 22-23 27 12 *": "20271228",
    "7,22,37,52 0-7 28 12 *": "20271228",
}
EARLY_PREWARM_CRON = "5 18 * * 5,6,0"

def startup_date_allowed(scheduled_cron, date8):
    if scheduled_cron == EARLY_PREWARM_CRON:
        return date8.startswith("2027")
    required = SPECIAL_SCHEDULE_DATES.get(scheduled_cron)
    return required is None or required == date8

CUTOFFS = {
    EARLY_PREWARM_CRON: "17:30",
    **{cron: "17:30" for cron in SPECIAL_SCHEDULE_DATES},
    "15 20 * * 5,6,0": "17:30",  # 05:15 JST early primary
    "15 21 * * 5,6,0": "17:30",  # 06:15 JST redundant start
    "45 22 * * *": "17:30",      # 07:45 JST primary
    "15 23 * * 5,6,0": "17:30",  # 08:15 JST redundant start
    "0 3 * * *": "17:30",        # 12:00 JST afternoon primary
    "7,22,37,52 22-23 * * 5,6,0": "17:30",  # 07:07-08:52 JST
    "7,22,37,52 0-7 * * 0,1,6": "17:30",    # 09:07-16:52 JST
}
MAX_RUNTIME_MINUTES = 335
MIN_USEFUL_REMAINING_SECONDS = 120
MORNING_START_HOUR = 7
MORNING_START_MINUTE = 30
MAX_STANDBY_MINUTES = 300


def overnight_standby_seconds(now: datetime) -> int:
    """Let an overnight cron arrival hand off before spending the live job's runtime."""
    if now.utcoffset() is None:
        raise ValueError("standby requires a timezone-aware clock")
    now = now.astimezone(JST)
    morning = now.replace(hour=MORNING_START_HOUR, minute=MORNING_START_MINUTE,
                          second=0, microsecond=0)
    until_morning = math.ceil((morning - now).total_seconds())
    return max(0, min(until_morning, MAX_STANDBY_MINUTES * 60))


def choose(event_name, scheduled_cron, date8, now=None, manual_minutes=None, watchdog_date=None):
    """Return {active, minutes, reason}. No side effects."""
    if event_name == "push":
        return {"active": False, "minutes": 0, "reason": "push_ci_only"}
    if len(date8) != 8 or not date8.isdigit():
        raise ValueError("invalid target JST date")
    try:
        day = datetime.strptime(date8, "%Y%m%d").date()
    except ValueError as exc:
        raise ValueError("invalid target JST date") from exc
    now = now or datetime.now(JST)
    if now.tzinfo is None:
        raise ValueError("now must have a timezone")
    now = now.astimezone(JST)
    if day != now.date():
        return {"active": False, "minutes": 0, "reason": "different_jst_date"}
    if event_name == "workflow_dispatch":
        try:
            minutes = int(str(manual_minutes if manual_minutes is not None else "120"))
        except ValueError as exc:
            raise ValueError("invalid manual live runtime") from exc
        if not 1 <= minutes <= MAX_RUNTIME_MINUTES:
            raise ValueError("manual live runtime outside safety bounds")
        if watchdog_date:
            if watchdog_date != date8:
                return {"active": False, "minutes": 0, "reason": "expired_watchdog_date"}
            cutoff = now.replace(hour=17, minute=30, second=0, microsecond=0)
            remaining = (cutoff - now).total_seconds()
            if remaining < MIN_USEFUL_REMAINING_SECONDS:
                return {"active": False, "minutes": 0, "reason": "watchdog_cutoff"}
            return {"active": True, "minutes": min(minutes, math.ceil(remaining / 60.0)),
                    "reason": "external_watchdog"}
        return {"active": True, "minutes": minutes, "reason": "manual"}
    if event_name != "schedule" or scheduled_cron not in CUTOFFS:
        raise ValueError("unregistered live event/cron; fail closed")
    if not startup_date_allowed(scheduled_cron,date8):
        return {"active":False,"minutes":0,"reason":"special_schedule_date_mismatch"}
    hour, minute = map(int, CUTOFFS[scheduled_cron].split(":"))
    cutoff = datetime(day.year, day.month, day.day, hour, minute, tzinfo=JST)
    remaining = (cutoff - now).total_seconds()
    if remaining < MIN_USEFUL_REMAINING_SECONDS:
        return {"active": False, "minutes": 0,
                "reason": "phase_cutoff_passed_or_imminent"}
    minutes = min(MAX_RUNTIME_MINUTES, math.ceil(remaining / 60.0))
    return {"active": True, "minutes": minutes, "reason": "within_phase_window"}


def planned_handoff_deadline(now, deadline, posts, formal_early=12):
    """Prefer a scheduled gap that leaves enough runtime for a second worker.

    Keep the existing deadline if there is no safe gap. No capture timing
    is changed; only the first worker's planned stop is moved earlier.
    """
    posts = sorted(set(posts))
    if not posts or deadline >= posts[-1]:
        return deadline
    earliest = max(now + timedelta(minutes=5),
                   posts[-1] - timedelta(minutes=MAX_RUNTIME_MINUTES))
    candidates = []
    for post, next_post in zip(posts, posts[1:]):
        next_window = next_post - timedelta(minutes=formal_early)
        gap = (next_window - post).total_seconds()
        if earliest <= post < deadline and gap >= 10 * 60:
            candidates.append((gap, post))
    return max(candidates)[1] if candidates else deadline


def report_session_outcome(phase, pending, missed, output_path=None):
    """Signal a planned handoff; never report a terminal incomplete session as success."""
    if not phase:
        return
    if phase not in {"first", "final"}:
        raise ValueError("invalid chained live session phase")
    handoff = phase == "first" and bool(pending)
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as stream:
            stream.write("handoff_required=" + str(handoff).lower() + "\n")
    if handoff:
        print("LIVE_HANDOFF_REQUIRED", len(pending), flush=True)
        return
    if pending or missed:
        raise SystemExit(f"LIVE_SESSION_INCOMPLETE pending={len(pending)} missed={len(missed)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    parser.add_argument("--standby", action="store_true",
                        help="Wait for the morning in the separate scheduled startup job")
    parser.add_argument("--startup-date-check", metavar="YYYYMMDD",
                        help="Check date-constrained startup before any provider request")
    args = parser.parse_args()
    if args.startup_date_check:
        cron = os.environ.get("KEIBAAI_EVENT_SCHEDULE", "")
        if cron not in CUTOFFS:
            raise SystemExit("unregistered scheduled startup")
        if len(args.startup_date_check)!=8 or not args.startup_date_check.isdigit():
            raise SystemExit("invalid JST startup date")
        datetime.strptime(args.startup_date_check,"%Y%m%d")
        print("allowed" if startup_date_allowed(cron,args.startup_date_check) else "out_of_scope")
        return
    if args.standby:
        seconds = overnight_standby_seconds(datetime.now(JST))
        print("LIVE_OVERNIGHT_STANDBY_SECONDS", seconds, flush=True)
        if seconds:
            time.sleep(seconds)
        return
    state = choose(
        os.environ.get("KEIBAAI_EVENT_NAME", ""),
        os.environ.get("KEIBAAI_EVENT_SCHEDULE", ""),
        os.environ.get("KEIBAAI_DATE8", ""),
        manual_minutes=os.environ.get("KEIBAAI_MAX_MINUTES_INPUT") or None,
        watchdog_date=os.environ.get("KEIBAAI_WATCHDOG_DATE") or None,
    )
    print("LIVE_SESSION_SLOT", state)
    if args.github_output:
        with Path(args.github_output).open("a", encoding="utf-8") as stream:
            stream.write("active=" + str(state["active"]).lower() + "\n")
            stream.write("minutes=" + str(state["minutes"]) + "\n")


if __name__ == "__main__":
    main()
