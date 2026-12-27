"""Dry-run the pilot using immutable historical inputs and a synthetic quote."""

from datetime import datetime, timedelta
import json
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from formal_portfolio_capture import digest
from jra_wide_pilot import SHADOW

from jra_wide_odds_source import parse_wide_page
from jra_wide_pilot import CAPTURE_NAME, PLAN_KEYS, capture, settle, validate_capture
from live_bundle_publisher import Outbox, PublishError
from jra_wide_pilot import capture_directory
from test_jra_wide_odds_source import LABEL
from test_jra_wide_odds_source import DATE, RACE, RECEIPT, URL, page
from itertools import combinations


ROOT = Path(__file__).resolve().parent.parent
NOW_SETTLED = datetime.fromisoformat("2026-11-24T12:00:00+09:00")


class JRAWidePilotTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        paths = (
            f"all_bet_v1/win/{RACE}.json", f"longshot_top3_v2/{RACE}.json",
            "ResultData.json", "WideValidation.json",
        )
        self.day = self.root / "reports" / DATE
        for name in paths:
            path = self.day / name
            path.parent.mkdir(parents=True, exist_ok=True)
            copy2(ROOT / "reports" / DATE / name, path)
        self.race = json.loads((self.day / paths[0]).read_text())["prediction"]
        self.snapshot = self.day / CAPTURE_NAME
        self.now = RECEIPT
        self.requests = 0

    def clock(self):
        return self.now

    def quote(self, rid, date, **kwargs):
        self.requests += 1
        self.assertEqual((rid, date, kwargs["entry_url"]), (RACE, DATE, URL))
        self.assertGreater(kwargs["request_timeout"], 0)
        numbers = sorted(h["number"] for h in self.race["horses"])
        # A high synthetic price ensures every rule has enough eligible pairs.
        html = page(pairs=[(a, b, "1000.0", "1100.0") for a, b in combinations(numbers, 2)])
        result = parse_wide_page(html, rid, date, numbers, kwargs["clock"]())
        result.update(sourceEntryURL=URL, sourceEntryPageSha256="a" * 64)
        return result

    def test_prior_refusal_blocks_optional_quote(self):
        from capture_integrity_runtime import record_jra_refusal
        record_jra_refusal(self.root, DATE, RACE, [RACE], self.now, "jra_entry_access_restricted_http_403")
        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock,
                                 fetch=lambda *a,**k:self.fail("must not fetch")), "fetchFailed")
        self.assertEqual(json.loads(self.snapshot.read_text())["quoteReason"], "officialAccessRestricted")

    def test_full_capture_publisher_and_settlement(self):
        state = capture(self.root, self.race, URL, clock=self.clock, fetch=self.quote)
        self.assertEqual(state, "verifiedAtDecision")
        record = validate_capture(json.loads(self.snapshot.read_text()), "2026-11-23")
        self.assertEqual(set(record["probabilityCards"]), PLAN_KEYS)
        self.assertEqual(set(record["oddsFilteredCards"]), PLAN_KEYS)
        self.assertEqual(record["officialWide"]["pairCount"], 105)
        self.now = NOW_SETTLED
        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock, fetch=self.quote), "alreadyFrozenToday")
        self.assertEqual(self.requests, 1)
        outbox = object.__new__(Outbox)
        outbox.date8, outbox.day = DATE, "2026-11-23"
        raw = self.snapshot.read_bytes()
        self.assertEqual(outbox.bytes_for_remote(f"reports/{DATE}/{CAPTURE_NAME}", raw, None), raw)
        self.assertEqual(outbox.bytes_for_remote(f"reports/{DATE}/{CAPTURE_NAME}", raw+b"\n", raw), raw)
        evaluation = settle(self.root, DATE, self.now)
        self.assertEqual(evaluation["state"], "settled")
        self.assertEqual(evaluation["captureFingerprint"], record["fingerprint"])
        self.assertEqual(len(evaluation["groups"]["oddsFilteredCards"]), 4)
        self.assertTrue(all(value["stakeYen"] == 300 for value in evaluation["groups"]["probabilityCards"].values()))
        self.assertEqual(raw, self.snapshot.read_bytes())

    def test_network_failure_preserves_probability_plans_without_prices(self):
        def fail(*args, **kwargs):
            raise TimeoutError

        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock, fetch=fail), "fetchFailed")
        result = settle(self.root, DATE, NOW_SETTLED)
        self.assertEqual(set(result["groups"]), {"probabilityCards"})

    def test_late_response_cannot_write_a_plan(self):
        def late(*args, **kwargs):
            self.now += timedelta(minutes=3)
            return self.quote_with_original_clock(*args, **kwargs)

        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock, fetch=late), "deadlineMissed")
        self.assertFalse(self.snapshot.exists())
        self.assertIsNone(settle(self.root, DATE, NOW_SETTLED))

    def quote_with_original_clock(self, *args, **kwargs):
        return self.quote(*args, **{**kwargs, "clock": lambda: RECEIPT})

    def test_missing_payout_kept_pending(self):
        capture(self.root, self.race, URL, clock=self.clock, fetch=self.quote)
        (self.day / "WideValidation.json").unlink()
        self.assertEqual(settle(self.root, DATE, NOW_SETTLED), {"state": "awaitingPayout"})

    def test_per_race_captures_two_races_and_keeps_first_bytes(self):
        first_path = capture_directory(self.root, DATE, RACE) / CAPTURE_NAME
        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock,
                                 fetch=self.quote, per_race=True), "verifiedAtDecision")
        first_bytes = first_path.read_bytes()
        second_id = "202603030603"
        for name in (f"all_bet_v1/win/{second_id}.json", f"longshot_top3_v2/{second_id}.json"):
            copy2(ROOT / "reports" / DATE / name, self.day / name)
        second_race = json.loads((self.day / "all_bet_v1" / "win" / (second_id + ".json")).read_text())["prediction"]
        self.now = datetime.fromisoformat("2026-11-23T10:35:00+09:00")

        second_url = URL.replace("2026030602", "2026030603")

        def second_quote(rid, date, **kwargs):
            self.assertEqual((rid, date), (second_id, DATE))
            numbers = sorted(h["number"] for h in second_race["horses"])
            html = page(update="10時34分現在オッズ", label=LABEL.replace("2レース", "3レース"),
                        pairs=[(a, b, "1000.0", "1100.0") for a, b in combinations(numbers, 2)])
            html = html.replace("10時15分", "10時45分")
            quote = parse_wide_page(html, rid, date, numbers, kwargs["clock"]())
            quote.update(sourceEntryURL=second_url, sourceEntryPageSha256="a" * 64)
            return quote

        self.assertEqual(capture(self.root, second_race, second_url, clock=self.clock,
                                 fetch=second_quote, per_race=True), "verifiedAtDecision")
        second_path = capture_directory(self.root, DATE, second_id) / CAPTURE_NAME
        self.assertTrue(second_path.is_file())
        self.now = NOW_SETTLED
        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock,
                                 fetch=self.quote, per_race=True), "alreadyFrozenRace")
        self.assertEqual(first_path.read_bytes(), first_bytes)
        evaluation = settle(self.root, DATE, self.now, race_id=RACE)
        self.assertEqual(evaluation["state"], "settled")
        counts = evaluation["rankedTicketCounts"]["probabilityCards"]["coherentV2"]
        self.assertEqual([counts[str(k)]["stakeYen"] for k in (1, 2, 3)], [100, 200, 300])
        self.assertEqual(counts["3"], evaluation["groups"]["probabilityCards"]["coherentV2/pairRank"])
        self.assertEqual(settle(self.root, DATE, self.now, race_id=second_id)["state"], "settled")
        self.assertFalse(self.snapshot.exists())
        outbox = object.__new__(Outbox)
        outbox.date8, outbox.day = DATE, "2026-11-23"
        remote_path = f"reports/{DATE}/jra_wide_pilot/{RACE}/{CAPTURE_NAME}"
        self.assertEqual(outbox.bytes_for_remote(remote_path, first_bytes + b"\n", first_bytes), first_bytes)
        with self.assertRaises(PublishError):
            outbox.bytes_for_remote(remote_path.replace(RACE, second_id), first_bytes, None)

    def test_per_race_failed_price_is_preserved_and_pending_payout_is_retryable(self):
        def fail(*args, **kwargs):
            raise TimeoutError

        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock,
                                 fetch=fail, per_race=True), "fetchFailed")
        path = capture_directory(self.root, DATE, RACE) / CAPTURE_NAME
        raw = path.read_bytes()
        self.assertEqual(set(settle(self.root, DATE, NOW_SETTLED, race_id=RACE)["groups"]),
                         {"probabilityCards"})
        (self.day / "WideValidation.json").unlink()
        self.assertEqual(settle(self.root, DATE, NOW_SETTLED, race_id=RACE), {"state": "awaitingPayout"})
        self.assertEqual(path.read_bytes(), raw)
        copy2(ROOT / "reports" / DATE / "WideValidation.json", self.day / "WideValidation.json")
        self.assertEqual(settle(self.root, DATE, NOW_SETTLED, race_id=RACE)["state"], "settled")

    def test_per_race_late_response_cannot_create_snapshot(self):
        def late(*args, **kwargs):
            self.now += timedelta(minutes=3)
            return self.quote_with_original_clock(*args, **kwargs)

        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock,
                                 fetch=late, per_race=True), "deadlineMissed")
        self.assertFalse((capture_directory(self.root, DATE, RACE) / CAPTURE_NAME).exists())

    def test_shadow_is_frozen_before_results_and_settled_with_same_budget(self):
        self.assertEqual(capture(self.root, self.race, URL, clock=self.clock,
                                 fetch=self.quote, per_race=True), "verifiedAtDecision")
        path = capture_directory(self.root, DATE, RACE) / CAPTURE_NAME
        raw = path.read_bytes()
        record = validate_capture(json.loads(raw), self.race["raceDate"])
        with patch("jra_wide_pilot.hit_return_cards", side_effect=AssertionError):
            settled = settle(self.root, DATE, NOW_SETTLED, race_id=RACE)
        for count in ("2", "3"):
            card = record[SHADOW]["cards"][count]
            self.assertEqual(card["state"], "selected")
            for label in ("baseline", "challenger"):
                self.assertEqual(settled[SHADOW][count][label]["stakeYen"], int(count) * 100)
        self.assertEqual(settled[SHADOW]["3"]["baseline"],
                         settled["groups"]["oddsFilteredCards"]["coherentV2/pairRank"])
        self.assertEqual(path.read_bytes(), raw)
        record[SHADOW]["cards"]["3"]["challenger"]["stakeYen"] = 400
        record.pop("fingerprint")
        record["fingerprint"] = digest(record)
        with self.assertRaisesRegex(ValueError, "invalid research card"):
            validate_capture(record, self.race["raceDate"])

    def test_optional_failure_keeps_original_capture(self):
        with patch("jra_wide_pilot.hit_return_cards", side_effect=ValueError):
            state = capture(self.root, self.race, URL, clock=self.clock, fetch=self.quote, per_race=True)
        self.assertEqual(state, "verifiedAtDecision")
        path = capture_directory(self.root, DATE, RACE) / CAPTURE_NAME
        self.assertNotIn(SHADOW, json.loads(path.read_text()))
        self.assertEqual(settle(self.root, DATE, NOW_SETTLED, race_id=RACE)["state"], "settled")

    def test_time_reserve_bypasses_shadow(self):
        def near_deadline(*args, **kwargs):
            result = self.quote(*args, **kwargs)
            self.now = datetime.fromisoformat("2026-11-23T10:06:58+09:00")
            return result
        with patch("jra_wide_pilot.hit_return_cards") as selector:
            state = capture(self.root, self.race, URL, clock=self.clock, fetch=near_deadline, per_race=True)
        self.assertEqual(state, "verifiedAtDecision")
        selector.assert_not_called()

    def test_review_keeps_replay_and_unpaid_captures_separate(self):
        from research_wide_hit_return_review import review
        capture(self.root, self.race, URL, clock=self.clock, fetch=self.quote, per_race=True)
        path = capture_directory(self.root, DATE, RACE) / CAPTURE_NAME
        report = review(self.root, DATE, NOW_SETTLED)["summary"]
        self.assertEqual(report["preRace"]["3"]["settled"], 1)
        self.assertEqual(report["replay"]["3"]["records"], 0)
        original = json.loads(path.read_text())
        del original[SHADOW], original["fingerprint"]
        original["fingerprint"] = digest(original)
        path.write_text(json.dumps(original))
        replay = review(self.root, DATE, NOW_SETTLED)["summary"]
        self.assertEqual(replay["preRace"]["3"]["records"], 0)
        self.assertEqual(replay["replay"]["3"], report["preRace"]["3"])
        (self.day / "WideValidation.json").unlink()
        pending = review(self.root, DATE, NOW_SETTLED)["summary"]["replay"]["2"]
        self.assertEqual(pending["pending"], 1)
        self.assertIsNone(pending["challenger"]["returnPct"])
        self.assertIsNone(pending["baseline"]["hitPct"])


if __name__ == "__main__":
    unittest.main()
