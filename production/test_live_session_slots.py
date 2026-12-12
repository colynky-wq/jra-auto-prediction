#!/usr/bin/env python3
"""No-network regression tests for serialized GitHub Actions live slots."""
from datetime import datetime, timedelta
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from live_session_slots import choose, JST, CUTOFFS, overnight_standby_seconds, report_session_outcome, planned_handoff_deadline

DAY = "20261115"


def clock(hour, minute, seconds=0, date=15):
    return datetime(2026, 11, date, hour, minute, seconds, tzinfo=JST)


class LiveSessionSlotTests(unittest.TestCase):
    def test_nov29_overnight_launch_reaches_first_capture_window(self):
        # The 01:29 worker on Nov 29 expired at 07:04. Its replacement was
        # ready at 10:17, after the Tokyo and Kyoto 1R and 2R capture windows.
        arrived = clock(1, 29, date=29)
        old_expiry = arrived + timedelta(minutes=choose(
            "schedule", "7,22,37,52 0-7 * * 0,1,6", "20261129", arrived
        )["minutes"])
        first_window = clock(9, 18, date=29)
        self.assertLess(old_expiry, first_window)

        worker_ready = arrived + timedelta(seconds=overnight_standby_seconds(arrived), minutes=3)
        runtime = choose(
            "schedule", "7,22,37,52 0-7 * * 0,1,6", "20261129", worker_ready
        )["minutes"]
        self.assertLess(worker_ready, first_window)
        self.assertGreater(worker_ready + timedelta(minutes=runtime), clock(10, 10, date=29))

    def test_standby_is_bounded_and_does_not_delay_morning_or_afternoon(self):
        for time_of_day, seconds in (
            ((0, 0), 300 * 60),
            ((5, 15), 135 * 60),
            ((7, 29, 55), 5),
            ((7, 30), 0),
            ((12, 0), 0),
        ):
            with self.subTest(time_of_day=time_of_day):
                self.assertEqual(overnight_standby_seconds(clock(*time_of_day)), seconds)

    def test_early_sessions_are_capped_not_truncated_at_old_handoff(self):
        # On-time morning jobs use at most 335 minutes per worker.
        for cron, start, expected in (
            ("15 20 * * 5,6,0", (5, 15), 335),
            ("15 21 * * 5,6,0", (6, 15), 335),
            ("45 22 * * *", (7, 45), 335),
            ("15 23 * * 5,6,0", (8, 15), 335),
            ("0 3 * * *", (12, 0), 330),
        ):
            with self.subTest(cron=cron):
                state = choose("schedule", cron, DAY, clock(*start))
                self.assertEqual((state["active"], state["minutes"]),
                                 (True, expected))

    def test_delayed_early_runner_can_bridge_verified_nov22_gap(self):
        early = "15 20 * * 5,6,0"
        # Actual Nov 22 early worker started at ~09:21. The old deadline
        # forced it to stop at 10:35, then the next worker started at 10:59.
        # It must be eligible to stay alive through that gap without creating
        # or backdating any formal prediction records.
        at_start = choose("schedule", early, DAY, clock(9, 21))
        self.assertEqual(at_start["minutes"], 335)
        self.assertTrue(choose("schedule", early, DAY, clock(10, 35))["active"])
        self.assertTrue(choose("schedule", early, DAY, clock(11, 7))["active"])
        self.assertTrue(choose("schedule", early, DAY, clock(12, 50))["active"])
        self.assertFalse(choose("schedule", early, DAY, clock(17, 29))["active"])

    def test_serialized_handoff_can_cover_rest_of_day(self):
        # With one active writer and one newest pending replacement, a worker
        # starting 09:21 can run its bounded 335 minutes until 14:56.
        # The queued heartbeat can then continue to the final cutoff.
        first = choose("schedule", "15 20 * * 5,6,0", DAY, clock(9, 21))
        self.assertEqual(first["minutes"], 335)
        second = choose("schedule", "7,22,37,52 0-7 * * 0,1,6",
                        DAY, clock(14, 56))
        self.assertEqual(second["minutes"], 154)
        self.assertFalse(choose("schedule", "0 3 * * *", DAY,
                                clock(17, 30))["active"])

    def test_start_after_phase_deadline_is_never_treated_as_live_success(self):
        for cron, end in CUTOFFS.items():
            hh, mm = [int(v) for v in end.split(":")]
            with self.subTest(cron=cron):
                self.assertFalse(choose("schedule", cron, DAY,
                                        clock(hh, mm))["active"])
                self.assertFalse(choose("schedule", cron, DAY,
                                        clock(hh, mm - 1))["active"])

    def test_staggered_heartbeats_serve_rest_of_day_without_replaying(self):
        morning = "7,22,37,52 22-23 * * 5,6,0"
        daytime = "7,22,37,52 0-7 * * 0,1,6"
        self.assertEqual(choose("schedule", morning, DAY, clock(7, 7))["minutes"], 335)
        self.assertEqual(choose("schedule", daytime, DAY, clock(10, 35))["minutes"], 335)
        self.assertEqual(choose("schedule", daytime, DAY, clock(16, 15))["minutes"], 75)
        self.assertFalse(choose("schedule", morning, DAY, clock(17, 29))["active"])
        self.assertFalse(choose("schedule", daytime, DAY, clock(17, 30))["active"])
        self.assertFalse(choose("schedule", daytime, DAY, clock(12, 0, date=16))["active"])

    def test_external_watchdog_date_and_cutoff(self):
        def run(hour, minute, watchdog_date=DAY, day=DAY):
            return choose("workflow_dispatch", "", day, clock(hour, minute),
                          manual_minutes="335", watchdog_date=watchdog_date)
        self.assertEqual(run(7, 0)["minutes"], 335)
        self.assertEqual(run(16, 15)["minutes"], 75)
        self.assertFalse(run(17, 29)["active"])
        self.assertFalse(run(7, 0, "20261114")["active"])
        self.assertEqual(choose("workflow_dispatch", "", DAY, clock(17, 29),
                                manual_minutes="120")["minutes"], 120)

    def test_dec12_expiry_requests_same_run_handoff(self):
        first = datetime(2026, 12, 12, 7, 33, tzinfo=JST)
        slot = choose("schedule", "15 20 * * 5,6,0", "20261212", first)
        self.assertEqual(first + timedelta(minutes=slot["minutes"]),
                         datetime(2026, 12, 12, 13, 8, tzinfo=JST))
        second = choose("schedule", "15 20 * * 5,6,0", "20261212",
                        datetime(2026, 12, 12, 13, 12, tzinfo=JST))
        self.assertEqual(second["minutes"], 258)
        with TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            report_session_outcome("first", list(range(16)), [], output)
            self.assertEqual(output.read_text(), "handoff_required=true\n")
            with self.assertRaises(SystemExit):
                report_session_outcome("final", ["race"], [], output)
            with self.assertRaises(SystemExit):
                report_session_outcome("final", [], ["race"], output)
            report_session_outcome("final", [], [], output)
            self.assertTrue(output.read_text().endswith("handoff_required=false\n"))

    def test_dec12_handoff_uses_lunch_gap_before_runtime_expiry(self):
        def dec(hour, minute):
            return datetime(2026, 12, 12, hour, minute, tzinfo=JST)
        posts = [dec(9, 45), dec(11, 25), dec(11, 35), dec(12, 5),
                 dec(13, 5), dec(13, 15), dec(13, 25), dec(16, 25)]
        # The actual day has closely spaced races through the afternoon;
        # insert the real intervening posts so no artificial gap is selected.
        posts += [dec(h, m) for h, m in [(9,55),(10,5),(10,15),(10,25),
                   (10,35),(10,45),(10,55),(11,5),(12,15),(12,25),
                   (12,35),(12,45),(12,55),(13,35),(13,45),(13,55),
                   (14,5),(14,15),(14,25),(14,40),(14,50),(15,0),
                   (15,15),(15,30),(15,45),(16,0),(16,15)]]
        self.assertEqual(planned_handoff_deadline(dec(7,33), dec(13,8), posts),
                         dec(11,35))
        self.assertEqual(planned_handoff_deadline(dec(12,0), dec(17,30), posts),
                         dec(17,30))

    def test_workflow_chains_serial_workers_without_another_cron(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/keibaai-live-permanent.yml").read_text()
        self.assertIn("handoff_required: ${{ steps.session.outputs.handoff_required }}", workflow)
        self.assertIn("needs: [race_day, monitor]", workflow)
        self.assertIn("needs.monitor.outputs.handoff_required == 'true'", workflow)
        self.assertIn("KEIBAAI_CHAIN_PHASE: 'final'", workflow)
        self.assertIn("keibaai-live-outbox-${{ github.run_id }}-handoff", workflow)

    def test_push_cannot_run_live_session(self):
        self.assertFalse(choose("push", "", "", clock(9, 30))["active"])

    def test_invalid_cron_date_and_manual_limits_are_fail_closed(self):
        with self.assertRaises(ValueError):
            choose("schedule", "wrong", DAY, clock(8, 0))
        with self.assertRaises(ValueError):
            choose("schedule", "15 20 * * 5,6,0", "20261199", clock(8, 0))
        self.assertFalse(choose("schedule", "15 20 * * 5,6,0",
                                DAY, clock(8, 0, date=16))["active"])
        self.assertEqual(choose("workflow_dispatch", "", DAY, clock(8, 0),
                                manual_minutes="120")["minutes"], 120)
        for invalid in ("0", "336", "text", "1;rm /"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                choose("workflow_dispatch", "", DAY, clock(8, 0),
                       manual_minutes=invalid)


if __name__ == "__main__":
    unittest.main()
