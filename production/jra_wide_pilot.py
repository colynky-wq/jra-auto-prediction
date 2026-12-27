"""Freeze original Wide research tickets by day or by race and settle saved plans."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import fcntl
import hashlib
import json
import math
from pathlib import Path

from aligned_portfolio_review import read, wide_results
from all_bet_baseline import race_key, result_state
from all_bet_forward import write_first
from capture_integrity_runtime import jra_optional_refusal_recorded, record_optional_jra_refusal
from jra_entry_source import JRAEntryAccessRestricted
from jra_win_odds_source import JRAAccessRestricted
from build_bet_research_data import checked_results
from formal_portfolio_capture import digest, stamp, window
from jra_wide_odds_source import fetch_jra_wide_odds
from jra_wide_research_archive import verify_snapshot
from live_bundle_publisher import atomic
from longshot_top3_v2_runtime import path_for as longshot_path
from research_longshot_wide_odds_replay import frozen_coherent_field, prices
from research_wide_four_way import MODELS, POLICIES, select_cards
from train_longshot_top3 import ROOT, odds_underdog
from win_odds_freshness import JST, MAX_AGE


VERSION = "jra-wide-pilot-v1"
CAPTURE_NAME = "JRAWidePilotCapture.json"
SETTLED_NAME = "JRAWidePilotSettlement.json"
RESEARCH_FOLDER = "jra_wide_pilot"
MODEL_PATH = ROOT / "research/model_candidates/wide_jra_pilot_v1/models.json"
MODEL_SHA256 = "7ad2d888ca48d8c817342eceb7541ed817b66ab39974b522b6d68c686e9887f4"
PLAN_KEYS = {f"{model}/{policy}" for model in MODELS for policy in POLICIES}
SHADOW = "wideHitReturnV1"
SHADOW_SHA = "d354c3d0d9dc90a854f82fb1d9bd967bb74ad819ae2930206fd278b7b0e26186"
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jra-wide-pilot")


def frozen_models():
    raw = MODEL_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MODEL_SHA256:
        raise ValueError("JRA Wide pilot model hash mismatch")
    return json.loads(raw)


def public_cards(cards, numbers):
    return {
        f"{model}/{policy}": {
            "probabilityAnyHit": float(chance),
            "tickets": [
                {"a": int(numbers[i][0]), "b": int(numbers[i][1]), "probability": probability}
                for i, probability in tickets
            ],
        }
        for (model, policy), (chance, tickets) in cards.items()
    }


def hit_return_cards(field, numbers, model, odds):
    from research_longshot_wide_coherent import outcome_probabilities
    from wide_hit_return_challenger import optimize
    if hashlib.sha256(Path(__file__).with_name("wide_hit_return_challenger.py").read_bytes()).hexdigest() != SHADOW_SHA:
        raise ValueError("unexpected research selector version")
    mass = outcome_probabilities(field, model)
    lower = [odds[tuple(pair)][0] for pair in numbers]
    return {"selectorSha256": SHADOW_SHA, "cards": {
        str(k): optimize(field.edges, mass, numbers, field.candidate_edges, lower, count=k)
        for k in (2, 3)
    }}


def validate_shadow(shadow, filtered, odds):
    if shadow["selectorSha256"] != SHADOW_SHA or set(shadow["cards"]) != {"2", "3"}:
        raise ValueError("incorrect research selector identity")
    for key, card in shadow["cards"].items():
        count = int(key)
        if card["state"] == "skip":
            if card["eligiblePairs"] >= count or "challenger" in card or "baseline" in card:
                raise ValueError("invalid skip")
        elif card["state"] == "selected" and card["eligiblePairs"] >= count:
            for mode in ("baseline", "challenger"):
                plan = card[mode]
                pairs = [tuple(pair) for pair in plan["pairs"]]
                if (len(pairs) != count or len(set(pairs)) != count
                        or any(pair not in odds or odds[pair][0] < count for pair in pairs)
                        or plan["stakeYen"] != 100 * count
                        or not 0 <= plan["probabilityAnyHit"] <= 1
                        or not math.isfinite(plan["expectedLowerPayoutYen"])):
                    raise ValueError("invalid research card")
            for metric in ("probabilityAnyHit", "expectedLowerPayoutYen"):
                if card["challenger"][metric] < card["baseline"][metric]:
                    raise ValueError("research floor violated")
        else:
            raise ValueError("unknown research decision")
    original = filtered["coherentV2/pairRank"]["tickets"]
    reference = shadow["cards"]["3"].get("baseline", {}).get("pairs", [])
    if sorted(reference) != sorted([[t["a"], t["b"]] for t in original]):
        raise ValueError("research reference differs from the original three tickets")


def validate_capture(record, day):
    unsigned = {key: value for key, value in record.items() if key != "fingerprint"}
    race = record["prediction"]
    rday, rid, start = race_key(race)
    if (record.get("version") != VERSION or record.get("researchOnly") is not True
            or record.get("modelSha256") != MODEL_SHA256 or record.get("fingerprint") != digest(unsigned)
            or rday != day or race.get("captureQuality") != "formal_10min"
            or race.get("predictionTiming") != "live_10min"
            or record["sourcePredictionSha256"] != digest(race)):
        raise ValueError("invalid JRA Wide pilot capture identity")
    clocks = [window(day, start, value) for value in (
        race["capturedAtJST"], record["longshotRecordedAtJST"], record["recordedAtJST"],
    )]
    if clocks != sorted(clocks):
        raise ValueError("invalid JRA Wide pilot capture chronology")
    numbers = {h["number"] for h in race["horses"]}
    sets = [record["probabilityCards"]]
    quote = record["officialWide"]
    if quote is not None:
        if (record["quoteStatus"] != "verifiedAtDecision"
                or stamp(quote["scheduledPostJST"]) != stamp(day + "T" + start)
                or set(quote["horseNumbers"]) != numbers
                or verify_snapshot(quote, day.replace("-", ""), rid, clocks[-1]) != record["quoteAgeSeconds"]):
            raise ValueError("official Wide quote differs from pilot capture")
        sets.append(record["oddsFilteredCards"])
    elif (record["quoteStatus"] not in {"missingEntryURL", "fetchFailed", "quoteInvalid"}
          or record["oddsFilteredCards"] is not None or record["quoteAgeSeconds"] is not None):
        raise ValueError("missing official Wide is not eligible for price selection")
    for index, bundle in enumerate(sets):
        if bundle.keys() != PLAN_KEYS:
            raise ValueError("four JRA Wide research plans required")
        for plan in bundle.values():
            tickets = plan["tickets"]
            planned = [(t["a"], t["b"]) for t in tickets]
            if (len(planned) != len(set(planned)) or len(planned) not in ({3} if index == 0 else {0, 3})
                    or any(a >= b or a not in numbers or b not in numbers for a, b in planned)
                    or not math.isfinite(plan["probabilityAnyHit"]) or not 0 <= plan["probabilityAnyHit"] <= 1
                    or any(not math.isfinite(t["probability"]) or not 0 <= t["probability"] <= 1 for t in tickets)):
                raise ValueError("invalid frozen Wide research plan")
    if SHADOW in record:
        if quote is None:
            raise ValueError("research card requires a verified quote")
        validate_shadow(record[SHADOW], record["oddsFilteredCards"], prices(quote))
    return record


def capture_directory(root, date8, race_id=None):
    if datetime.strptime(date8, "%Y%m%d").strftime("%Y%m%d") != date8:
        raise ValueError("invalid Wide research date")
    directory = Path(root) / "reports" / date8
    if race_id is None:
        return directory
    if len(race_id) != 12 or not race_id.isdigit() or race_id[:4] != date8[:4]:
        raise ValueError("invalid Wide research race ID")
    return directory / RESEARCH_FOLDER / race_id


def capture(root, race, entry_url, *, clock=lambda: datetime.now(JST),
            fetch=fetch_jra_wide_odds, per_race=False):
    day, rid, start = race_key(race)
    date8 = day.replace("-", "")
    directory = capture_directory(root, date8, rid if per_race else None)
    destination = directory / CAPTURE_NAME
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".jra_wide_pilot.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "captureInProgress"
        if destination.is_file():
            existing = validate_capture(read(destination), day)
            if per_race and existing["prediction"]["raceID"] != rid:
                raise ValueError("Wide research path identity mismatch")
            return "alreadyFrozenRace" if per_race else "alreadyFrozenToday"
        now = clock()
        window(day, start, now.isoformat())
        if (race.get("predictionTiming") != "live_10min"
                or race.get("captureQuality") != "formal_10min" or stamp(race["capturedAtJST"]) > now):
            return "ineligiblePrediction"
        input_path = longshot_path(root, day, rid)
        if not input_path.is_file():
            return "missingLongshotInput"
        saved = read(input_path)
        if stamp(saved["recordedAtJST"]) > now:
            raise ValueError("longshot record is from the future")
        horses = sorted(race["horses"], key=lambda h: h["number"])
        longshots = odds_underdog([h["popularity"] for h in horses], [h["odds"] for h in horses])
        if len(horses) < 8 or not longshots.any():
            return "ineligibleField"
        field, numbers = frozen_coherent_field(race, horses, longshots, saved)
        models = frozen_models()
        baseline = public_cards(select_cards(field, models, numbers), numbers)
        deadline = stamp(day + "T" + start) - timedelta(minutes=8) + timedelta(microseconds=1)
        quote = None
        status = "missingEntryURL"
        reason = None
        if entry_url and jra_optional_refusal_recorded(root, date8):
            status, reason = "fetchFailed", "officialAccessRestricted"
        elif entry_url:
            remaining = (deadline - clock()).total_seconds()
            if remaining <= 0:
                return "deadlineMissed"
            try:
                quote = fetch(rid, date8, entry_url=entry_url, clock=clock,
                              request_timeout=min(8, remaining / 4))
            except (JRAAccessRestricted, JRAEntryAccessRestricted) as exc:
                record_optional_jra_refusal(root, date8, rid, clock(), str(exc))
                status, reason = "fetchFailed", str(exc)
            except Exception as exc:
                status = "fetchFailed"
                reason = type(exc).__name__

        age = None
        filtered = None
        if quote is not None:
            try:
                decision = clock()
                age = verify_snapshot(quote, date8, rid, decision)
                odds = prices(quote)
                if (stamp(quote["scheduledPostJST"]) != stamp(day + "T" + start)
                        or set(odds) != set(map(tuple, numbers))):
                    raise ValueError("official Wide roster or start differs")
                filtered = public_cards(select_cards(field, models, numbers, odds), numbers)
                status = "verifiedAtDecision"
            except (ValueError, KeyError, TypeError) as exc:
                quote, age, filtered = None, None, None
                status, reason = "quoteInvalid", str(exc)

        # Optional paired study, only within the existing pilot. Reserve time
        # for the original first write and recheck freshness after computation.
        shadow = None
        if per_race and quote is not None:
            expires = stamp(quote["freshnessEvidence"]["sourceUpdatedAtJST"]) + MAX_AGE
            if min(expires, deadline) - clock() > timedelta(seconds=5):
                try:
                    proposed = hit_return_cards(field, numbers, models["coherentV2"], odds)
                    validate_shadow(proposed, filtered, odds)
                    shadow = proposed
                except Exception as exc:
                    print("WIDE_SHADOW_UNAVAILABLE", rid, type(exc).__name__)
            else:
                print("WIDE_SHADOW_TIME_RESERVE", rid)
        now = clock()
        if now >= deadline:
            return "deadlineMissed"
        if quote is not None:
            try:
                age = verify_snapshot(quote, date8, rid, now)
            except ValueError as exc:
                quote, age, filtered = None, None, None
                status, reason = "quoteInvalid", str(exc)
        record = {
            "version": VERSION, "researchOnly": True, "recordedAtJST": now.isoformat(),
            "prediction": race, "sourcePredictionSha256": digest(race),
            "longshotRecordedAtJST": saved["recordedAtJST"], "longshotFingerprint": saved["recordFingerprint"],
            "modelSha256": MODEL_SHA256, "probabilityCards": baseline,
            "officialWide": quote, "quoteStatus": status, "quoteReason": reason,
            "quoteAgeSeconds": age, "oddsFilteredCards": filtered,
        }
        if shadow is not None and quote is not None:
            record[SHADOW] = shadow
        record["fingerprint"] = digest(record)
        validate_capture(record, day)
        if quote is not None:
            deadline = min(deadline, stamp(quote["freshnessEvidence"]["sourceUpdatedAtJST"]) + MAX_AGE
                           + timedelta(microseconds=1))
        return status if write_first(destination, record, deadline, clock) else "deadlineMissed"


def schedule(root, race, entry_url, *, per_race=False):
    def worker():
        try:
            state = capture(root, race, entry_url, per_race=per_race)
            print("JRA_WIDE_PILOT_CAPTURE", race["raceID"], state, flush=True)
        except Exception as exc:
            print("WARNING: JRA_WIDE_PILOT_CAPTURE", race["raceID"], type(exc).__name__, str(exc), flush=True)

    return _executor.submit(worker)


def evaluate_tickets(tickets, payouts):
    pairs = [payouts[f"{t['a']:02}{t['b']:02}"] for t in tickets]
    stake = 100 * len(pairs)
    payout = sum(value for _, value in pairs)
    return {
        "stakeYen": stake, "payoutYen": payout, "hits": sum(hit for hit, _ in pairs),
        "returnPct": 100 * payout / stake if stake else None,
        "torigami": 0 < payout < stake, "skipped": not pairs,
    }


def settle(root, date8, now, *, race_id=None):
    directory = Path(root) / "reports" / date8
    path = capture_directory(root, date8, race_id) / CAPTURE_NAME
    if not path.is_file():
        return None
    day = datetime.strptime(date8, "%Y%m%d").date().isoformat()
    record = validate_capture(read(path), day)
    race = record["prediction"]
    rid = race["raceID"]
    if race_id is not None and rid != race_id:
        raise ValueError("Wide research path identity mismatch")
    saved = read(longshot_path(root, day, rid))
    if saved.get("recordFingerprint") != record["longshotFingerprint"]:
        raise ValueError("pilot and first longshot capture differ")
    actual = checked_results(directory / "ResultData.json", day, now).get((day, rid))
    state, finish = result_state(race, actual)
    if state != "matched":
        return {"state": state}
    payouts = wide_results(root, race, finish)
    if not payouts:
        return {"state": "awaitingPayout"}

    report = {"version": VERSION, "researchOnly": True, "raceDate": day, "raceID": rid,
              "state": "settled", "captureFingerprint": record["fingerprint"],
              "quoteStatus": record["quoteStatus"], "groups": {}}
    for name in ("probabilityCards", "oddsFilteredCards"):
        if record[name] is None:
            continue
        outcomes = {}
        for label, plan in record[name].items():
            outcomes[label] = evaluate_tickets(plan["tickets"], payouts)
        report["groups"][name] = outcomes
    if race_id is not None:
        report["rankedTicketCounts"] = {}
        for name in ("probabilityCards", "oddsFilteredCards"):
            if record[name] is None:
                continue
            report["rankedTicketCounts"][name] = {
                model: {
                    str(count): evaluate_tickets(record[name][model + "/pairRank"]["tickets"][:count], payouts)
                    for count in (1, 2, 3)
                }
                for model in MODELS
            }
    if SHADOW in record:
        report[SHADOW] = {}
        for count, card in record[SHADOW]["cards"].items():
            comparison = {"state": card["state"]}
            if card["state"] == "selected":
                for label in ("baseline", "challenger"):
                    tickets = [{"a": a, "b": b} for a, b in card[label]["pairs"]]
                    comparison[label] = evaluate_tickets(tickets, payouts)
            report[SHADOW][count] = comparison
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, help="YYYYMMDD")
    args = parser.parse_args()
    date8 = datetime.strptime(args.date, "%Y%m%d").strftime("%Y%m%d")
    if date8 != args.date:
        parser.error("date must use YYYYMMDD")
    day_path = capture_directory(ROOT, date8)
    paths = sorted((day_path / RESEARCH_FOLDER).glob("*/" + CAPTURE_NAME))
    if (day_path / CAPTURE_NAME).is_file():
        paths.insert(0, day_path / CAPTURE_NAME)
    failed = []
    for path in paths:
        race_id = None if path.parent == day_path else path.parent.name
        try:
            result = settle(ROOT, date8, datetime.now(JST), race_id=race_id)
            print("JRA_WIDE_PILOT_SETTLEMENT", race_id or "daily",
                  result["state"] if result else "noCapture")
            if result and result["state"] == "settled":
                atomic(path.with_name(SETTLED_NAME),
                       (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8"))
        except (ValueError, KeyError, OSError, TypeError) as exc:
            failed.append(race_id or "daily")
            print("JRA_WIDE_PILOT_SETTLEMENT_FAILED", race_id or "daily", type(exc).__name__)
    if failed:
        raise ValueError("Wide research settlement failed for " + ", ".join(failed))


if __name__ == "__main__":
    main()
