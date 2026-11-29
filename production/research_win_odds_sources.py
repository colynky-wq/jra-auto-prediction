"""Compare one same-race, pre-post win-odds observation from each provider."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import datetime, timedelta
import json
import math
import os
import re
import sys

import requests

from jra_entry_source import JRAEntryAccessRestricted
from jra_win_odds_source import JRAAccessRestricted, fetch_jra_win_odds
from win_odds_freshness import JST, WinOddsFreshnessError, validate_win_odds_freshness
from win_odds_retry import WinOddsFetchError


WINDOW_OPEN = timedelta(minutes=12)
WINDOW_CLOSE = timedelta(minutes=8)
MAX_REQUEST_SKEW = 2
MAX_RECEIPT_SKEW = 30


def in_window(post, at):
    return WINDOW_CLOSE <= post - at <= WINDOW_OPEN


def compare(race_id, post, expected_numbers, fetchers, *, clock=lambda: datetime.now(JST)):
    """Attempt once per provider and retain distinct retrieval and eligibility outcomes."""
    if set(fetchers) != {"netkeiba_api", "jra_official_web"}:
        raise ValueError("one netkeiba adapter and one JRA adapter are required")
    if not in_window(post, clock()):
        raise ValueError("today's race must be 8 to 12 minutes from the supplied post time")

    def observe(provider, fetch):
        requested = clock()
        record = {"requestedAtJST": requested.isoformat()}
        received = None

        def receive():
            nonlocal received
            received = clock()
            return received

        if not in_window(post, requested):
            return {**record, "status": "request_outside_window"}, None, None
        try:
            rows, payload = fetch(receive)
        except (JRAAccessRestricted, JRAEntryAccessRestricted) as exc:
            record.update(status="access_restricted", detail=str(exc))
        except WinOddsFreshnessError as exc:
            record.update(status="freshness_rejected", detail=str(exc))
        except (WinOddsFetchError, requests.RequestException) as exc:
            record.update(status="fetch_rejected", detail=str(exc))
        else:
            if received is None:
                receive()
            nums = rows["馬番"].tolist()
            prices = rows["単勝オッズ"].tolist()
            record["horseCount"] = len(nums)
            record["sourceUpdatedAtReported"] = payload.get("data", {}).get("official_datetime")
            if provider == "jra_official_web" and (
                payload.get("sourceRaceID") != race_id
                or payload.get("sourceRaceDateJST") != post.strftime("%Y%m%d")
            ):
                record["status"] = "race_identity_mismatch"
            elif len(nums) != len(expected_numbers) or set(nums) != expected_numbers:
                record["status"] = "field_mismatch"
            elif any(not math.isfinite(price) or price < 1 for price in prices):
                record["status"] = "invalid_prices"
            elif not in_window(post, received):
                record["status"] = "receipt_outside_window"
            else:
                try:
                    evidence = validate_win_odds_freshness(payload, received)
                except WinOddsFreshnessError as exc:
                    record.update(status="freshness_rejected", detail=str(exc))
                else:
                    record.update(status="verified_at_receipt", freshness=evidence)
                    return {**record, "receivedAtJST": received.isoformat()}, received, payload
        if received is not None:
            record["receivedAtJST"] = received.isoformat()
        return record, received, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {name: pool.submit(observe, name, fetch) for name, fetch in fetchers.items()}
        observations = {name: future.result() for name, future in futures.items()}

    records = {name: result[0] for name, result in observations.items()}
    requests_at = [datetime.fromisoformat(r["requestedAtJST"]) for r in records.values()]
    seconds_between_requests = (max(requests_at) - min(requests_at)).total_seconds()
    paired_attempt = (seconds_between_requests <= MAX_REQUEST_SKEW
                      and all(in_window(post, at) for at in requests_at))
    receipts = [received for _, received, _ in observations.values() if received is not None]
    seconds_between_receipts = None
    comparison_at = None
    if len(receipts) == 2:
        seconds_between_receipts = (max(receipts) - min(receipts)).total_seconds()
        if (paired_attempt and seconds_between_receipts <= MAX_RECEIPT_SKEW
                and all(in_window(post, at) for at in receipts)):
            comparison_at = max(receipts)

    for record, _, payload in observations.values():
        if comparison_at is not None and payload is not None:
            try:
                record["ageSecondsAtComparison"] = validate_win_odds_freshness(
                    payload, comparison_at
                )["sourceAgeSecondsAtReceipt"]
            except WinOddsFreshnessError as exc:
                record.update(status="freshness_rejected_at_comparison", detail=str(exc))
            else:
                record["status"] = "verified_at_comparison"

    return {
        "raceID": race_id,
        "raceDate": post.date().isoformat(),
        "scheduledPostJST": post.isoformat(),
        "expectedHorseNumbers": sorted(expected_numbers),
        "pairedAttempt": paired_attempt,
        "requestSeparationSeconds": seconds_between_requests,
        "receiptSeparationSeconds": seconds_between_receipts,
        "comparisonAtJST": comparison_at.isoformat() if comparison_at else None,
        "sources": records,
    }


def main():
    args = ArgumentParser(description=__doc__)
    args.add_argument("race_id", help="12-digit race ID")
    args.add_argument("post_jst", help="Official scheduled post, e.g. 2026-11-30T14:05+09:00")
    args.add_argument("--active-horses", type=int, nargs="+", required=True,
                      help="Active horse numbers from an independently checked entry list")
    args.add_argument("--live", action="store_true", help="Explicit opt-in to a single live comparison")
    spec = args.parse_args()
    if not spec.live:
        args.error("live retrieval requires --live")
    try:
        post = datetime.fromisoformat(spec.post_jst)
    except ValueError:
        args.error("post_jst must be an ISO timestamp with a +09:00 offset")
    if post.utcoffset() != timedelta(hours=9):
        args.error("post_jst must use the +09:00 offset")
    numbers = set(spec.active_horses)
    if (not re.fullmatch(r"\d{12}", spec.race_id)
            or len(numbers) != len(spec.active_horses) or len(numbers) < 2
            or not numbers.issubset(range(1, 19))):
        args.error("provide a 12-digit race ID and at least two distinct active horse numbers")
    if os.environ.get("KEIBAAI_ODDS_SOURCE", "netkeiba_api").strip() != "netkeiba_api":
        args.error("the production adapter must be set to netkeiba_api for this comparison")

    from live_monitor_dry_run import fetch_win_odds

    def official(receive):
        with requests.Session() as session:
            return fetch_jra_win_odds(spec.race_id, post.strftime("%Y%m%d"),
                                      session=session, clock=receive)

    def netkeiba(receive):
        result = fetch_win_odds(spec.race_id)
        receive()
        return result

    try:
        with redirect_stdout(sys.stderr):
            report = compare(spec.race_id, post, numbers,
                             {"netkeiba_api": netkeiba, "jra_official_web": official})
    except ValueError as exc:
        args.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
