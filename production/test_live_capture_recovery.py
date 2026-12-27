from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest

from live_capture_policy import (
    FORMAL_TIMING_MARKER,
    RECOVERY_TIMING_MARKER,
    classify_capture_timing,
    missed_capture_reason,
    formal_window_loss_reason,
)
from live_recording_resume import published_race_ids


class LiveCapturePolicyTests(unittest.TestCase):
    def classify(self, remaining: float):
        return classify_capture_timing(
            remaining,
            formal_early=12.0,
            formal_late=8.0,
            recovery_late=5.0,
        )

    def test_capture_window_boundaries_do_not_mislabel_late_recovery(self):
        self.assertIsNone(self.classify(12.01))
        self.assertEqual(self.classify(12.0), FORMAL_TIMING_MARKER)
        self.assertEqual(self.classify(10.0), FORMAL_TIMING_MARKER)
        self.assertEqual(self.classify(8.0), FORMAL_TIMING_MARKER)
        self.assertEqual(self.classify(7.99), RECOVERY_TIMING_MARKER)
        self.assertEqual(self.classify(5.0), RECOVERY_TIMING_MARKER)
        self.assertIsNone(self.classify(4.99))

    def test_missed_reason_distinguishes_startup_and_runtime(self):
        post = datetime.fromisoformat("2026-11-23T09:45:00+09:00")
        self.assertEqual(missed_capture_reason(
            worker_ready=post + timedelta(minutes=6), post=post,
            recovery_late=5, attempts=0, last_error=None),
            "startup_after_capture_deadline")
        self.assertEqual(missed_capture_reason(
            worker_ready=post - timedelta(minutes=30), post=post,
            recovery_late=5, attempts=0, last_error=None),
            "capture_window_elapsed_without_attempt")
        self.assertEqual(missed_capture_reason(
            worker_ready=post - timedelta(minutes=30), post=post,
            recovery_late=5, attempts=2, last_error="stale odds"),
            "capture_attempt_failed: stale odds")
        self.assertEqual(missed_capture_reason(
            worker_ready=post - timedelta(minutes=5), post=post,
            recovery_late=5, attempts=0, last_error=None),
            "capture_window_elapsed_without_attempt")

    def test_formal_window_loss_is_diagnosed_before_late_recovery(self):
        post = datetime.fromisoformat("2026-11-30T13:15:00+09:00")

        def reason(remaining, ready_minutes, attempts=0, last_error=None):
            return formal_window_loss_reason(
                remaining_minutes=remaining, formal_late=8.0,
                worker_ready=post - timedelta(minutes=ready_minutes),
                post=post, attempts=attempts, last_error=last_error,
            )

        self.assertIsNone(reason(12, 30))
        self.assertIsNone(reason(8, 30))
        self.assertEqual(reason(7.99, 7.99), "startup_after_capture_deadline")
        self.assertEqual(reason(7.99, 30), "capture_window_elapsed_without_attempt")
        self.assertEqual(reason(7.99, 8), "capture_window_elapsed_without_attempt")
        self.assertEqual(reason(7.99, 30, 2, "stale odds"),
                         "capture_attempt_failed: stale odds")
        self.assertEqual(self.classify(7.99), RECOVERY_TIMING_MARKER)

    @staticmethod
    def race(timing: str) -> dict:
        return {
            'raceID': '202608040710',
            'raceDate': '2026-10-18',
            'startTime': '14:55',
            'predictionTiming': timing,
            'horses': [
                {
                    'number': n,
                    'name': str(n),
                    'aiProbability': 20.0,
                    'marketProbability': 20.0,
                    'aiTop2Probability': 40.0,
                    'marketTop2Probability': 40.0,
                    'aiTop3Probability': 60.0,
                    'marketTop3Probability': 60.0,
                }
                for n in (1, 2)
            ],
        }

    def test_quarantined_late_recovery_resumes_without_formal_sidecars(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            row = self.race(RECOVERY_TIMING_MARKER)
            recovery = root / 'reports' / '20261018' / 'late_recovery'
            recovery.mkdir(parents=True)
            (recovery / (row['raceID'] + '.json')).write_text(json.dumps(row), encoding='utf-8')
            schedule = [{'race_id': row['raceID'], 'start_time': row['startTime']}]
            self.assertEqual(
                published_race_ids(root, '20261018', schedule, require_research=True),
                {row['raceID']},
            )

    def test_recovery_row_inside_racedata_is_not_formal_resume_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            row = self.race(RECOVERY_TIMING_MARKER)
            (root / 'RaceData.json').write_text(json.dumps([row]), encoding='utf-8')
            schedule = [{'race_id': row['raceID'], 'start_time': row['startTime']}]
            self.assertEqual(
                published_race_ids(root, '20261018', schedule, require_research=False),
                set(),
            )

    def test_formal_capture_still_requires_formal_research_when_requested(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            row = self.race(FORMAL_TIMING_MARKER)
            (root / 'RaceData.json').write_text(json.dumps([row]), encoding='utf-8')
            schedule = [{'race_id': row['raceID'], 'start_time': row['startTime']}]
            self.assertEqual(
                published_race_ids(root, '20261018', schedule, require_research=True),
                set(),
            )
            self.assertEqual(
                published_race_ids(root, '20261018', schedule, require_research=False),
                {row['raceID']},
            )


if __name__ == '__main__':
    unittest.main()
