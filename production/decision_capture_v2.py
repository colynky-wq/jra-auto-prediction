"""One early observation, separate from the official V1 publication."""
import json
import os
import tempfile

from decision_v2 import forecast, check_time, challenger
from capture_integrity_runtime import jra_optional_refusal_recorded
from jra_entry_source import JRAEntryAccessRestricted
from jra_win_odds_source import parse_jra_win_odds, JRAAccessRestricted
from jra_wide_odds_source import JRAWideOddsError, fetch_jra_wide_odds


def due(base, pending, attempted, deadline):
    # One-day research pause: prioritize formal T-10 capture after 12/26's
    # denied optional T-25 request. Do not alter the provider refusal guard.
    if base.TARGET_DATE8 == "20261227" or jra_optional_refusal_recorded(base.HERE.parent, base.TARGET_DATE8):
        return None
    now = base.now_jst()
    if (deadline - now).total_seconds() < 90:
        return None
    candidate = None
    for race in pending:
        remaining = (base.race_post_datetime(base.TARGET_DATE8, race["start_time"]) - now).total_seconds()
        if 0 <= remaining <= 840:
            return None
        if 1500 <= remaining <= 1560 and race["race_id"] not in attempted:
            candidate = race
    return candidate


def freeze(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parents[3]) as tmp:
        tmp.write(json.dumps(record, ensure_ascii=False, allow_nan=False).encode())
        tmp.flush()
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            pass


def capture(base, topk, race, hist, target_date):
    rid, day = race["race_id"], base.TARGET_DATE8
    path = base.HERE.parent / "reports" / day / "decision_v2" / (rid + ".json")
    if path.exists() or jra_optional_refusal_recorded(base.HERE.parent, day):
        return
    post = base.race_post_datetime(day, race["start_time"])
    record = dict(version=2, raceID=rid, day=day, scheduledPost=post.isoformat(),
                  researchOnly=True, action="hold", status="unavailable")
    try:
        if race.get("surface") not in {"芝", "ダ"} or not race.get("distance"):
            raise ValueError("course")
        entry = base.fetch_jra_entry_table(rid, day, base.JST, observe_win_odds_navigation=True,
                                           read_only_snapshot=True)
        html = entry[0].attrs.pop("entryHTML")
        requested = base.now_jst()
        observation = []

        def observe(html, received):
            odds, payload = parse_jra_win_odds(html, rid, day, received)
            evidence = payload["preflightFreshnessEvidence"]
            record["win"] = evidence
            observation.extend((odds, payload, evidence, requested, received))

        wide = fetch_jra_wide_odds(rid, day, entry_url=entry[2], entry_html=html, clock=base.now_jst,
                                   request_timeout=5, win_observer=observe, early_research=True)
        record["officialWide"] = wide
        if set(observation[0]["馬番"]) != set(entry[0]["馬番"]):
            raise ValueError("field changed")
        out = topk.predict_observation(race, hist, target_date, observation, entry)
        horses = [dict(number=int(h["馬番"]), name=h["馬名"], odds=float(h["単勝オッズ"]),
                       aiProbability=float(h["AI勝率(%)"])) for h in out.to_dict("records")]
        record["horses"] = horses
        result = forecast(horses, wide["pairs"])
        try:
            result["half"] = challenger(result["ai"], wide["pairs"])
        except ValueError:
            record["halfStatus"] = "invalid_proxy"
        now = base.now_jst()
        status = check_time(rid, day, post, now, record["win"], wide)
        record.update(status=status, recordedAt=now.isoformat())
        if status == "verified":
            record.update(result)
    except (JRAAccessRestricted, JRAEntryAccessRestricted):
        raise
    except Exception as exc:
        record.update(error=type(exc).__name__, recordedAt=base.now_jst().isoformat())
        if isinstance(exc, JRAWideOddsError):
            record["errorDetail"] = str(exc)[:160]
        print("DECISION_V2_UNAVAILABLE", rid, repr(exc))
    freeze(path, record)
    print("DECISION_V2", rid, record["status"])
