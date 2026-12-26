"""Bounded, research-only one-attempt JRA trio pilot; never gates formal capture."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import fcntl
import json
from pathlib import Path

from all_bet_forward import write_first
from capture_integrity_runtime import jra_optional_refusal_recorded, record_optional_jra_refusal
from jra_entry_source import JRAEntryAccessRestricted
from jra_win_odds_source import JRAAccessRestricted
from jra_trio_odds_source import fetch_jra_trio_odds, save_research
from win_odds_freshness import JST
from formal_portfolio_capture import digest

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jra-trio-pilot")


def capture(root, race, entry_url, *, clock=lambda: datetime.now(JST), fetch=fetch_jra_trio_odds):
    day, rid = race["raceDate"], race["raceID"]
    date8 = day.replace("-", "")
    post = datetime.fromisoformat(day+"T"+race["startTime"]).replace(tzinfo=JST)
    deadline = post-timedelta(minutes=8)
    now = clock()
    if (race.get("captureQuality") != "formal_10min" or race.get("predictionTiming") != "live_10min"
            or not timedelta(minutes=8, seconds=30) <= post-now <= timedelta(minutes=12)
            or not entry_url):
        return "notEligible"
    folder = Path(root)/"reports"/date8
    folder.mkdir(parents=True, exist_ok=True)
    if jra_optional_refusal_recorded(root, date8):
        return "officialAccessRestricted"
    with (folder/".jra_trio_pilot.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        if jra_optional_refusal_recorded(root, date8):
            return "officialAccessRestricted"
        attempt = folder/"JRATrioPilotAttempt.json"
        if attempt.exists():
            return "alreadyAttempted"
        claim = {"version":"jra-trio-pilot-v1","researchOnly":True,"raceID":rid,"raceDate":day,
                 "requestedAtJST":now.isoformat(),"status":"attempted"}
        claim["recordFingerprint"] = digest(claim)
        if write_first(attempt,claim,deadline,clock) is None:
            return "deadlineMissed"
        outcome, reason = "fetchFailed", None
        try:
            remaining = (deadline-clock()).total_seconds()
            if remaining <= 0:
                raise ValueError("deadline elapsed")
            snap = fetch(rid,date8,entry_url=entry_url,clock=clock,request_timeout=min(8,remaining/4))
            if (snap["raceID"] != rid or snap["raceDate"] != day
                    or datetime.fromisoformat(snap["scheduledPostJST"]) != post
                    or set(snap["horseNumbers"]) != {int(h["number"]) for h in race["horses"]}):
                raise ValueError("race or roster mismatch")
            outcome = "verifiedSaved" if save_research(root,snap,clock=clock) else "deadlineMissed"
        except (JRAAccessRestricted, JRAEntryAccessRestricted) as exc:
            record_optional_jra_refusal(root, date8, rid, clock(), str(exc))
            reason = str(exc)
        except Exception as exc:
            reason = type(exc).__name__
        record = {"version":"jra-trio-pilot-v1","researchOnly":True,"raceID":rid,"raceDate":day,
                  "recordedAtJST":clock().isoformat(),"status":outcome,"reason":reason}
        record["recordFingerprint"] = digest(record)
        # Outcome may describe a late failure, never substitute it for an interim quote.
        write_first(folder/"JRATrioPilotOutcome.json",record,clock()+timedelta(seconds=30),clock)
        return outcome


def schedule(root, race, entry_url):
    def worker():
        try:
            print("JRA_TRIO_PILOT",race["raceID"],capture(root,race,entry_url),flush=True)
        except Exception as exc:
            print("WARNING: JRA_TRIO_PILOT",race["raceID"],type(exc).__name__,flush=True)
    return _pool.submit(worker)
