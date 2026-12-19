import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from odds_observation_quality import assess, archive_observation

PATH = "reports/20261219/all_bet_v1/win/202606050101.json"


def raw(*, source="2026-12-19 09:20:00", receipt="2026-12-19T09:50:00+09:00",
        recorded=None, status="ready", raceid="202606050101", odds=None):
    return json.dumps({
        "prediction": {"raceDate": "2026-12-19", "raceID": raceid, "startTime": "10:00"},
        "betType": "win", "apiStatus": "middle", "status": status,
        "officialDatetime": source, "receivedAtJST": receipt,
        "recordedAtJST": recorded or receipt, "odds": {"01": {"low": 2, "high": 2}} if odds is None else odds,
    }).encode()


class QualityTests(unittest.TestCase):
    def test_fresh_exact_boundary(self):
        r = assess(PATH, raw())
        self.assertEqual(r["freshnessStatus"], "fresh")
        self.assertEqual(r["sourceAgeAtReceiptSeconds"], 1800)
        self.assertTrue(r["qualityOnlyPass"])
        self.assertFalse(r["formalEligibilityDetermined"])

    def test_stale_one_second(self):
        r = assess(PATH, raw(source="2026-12-19 09:19:59"))
        self.assertEqual(r["freshnessStatus"], "stale_at_receipt")
        self.assertFalse(r["qualityOnlyPass"])

    def test_stale_at_record(self):
        r = assess(PATH, raw(recorded="2026-12-19T09:50:01+09:00"))
        self.assertEqual(r["freshnessStatus"], "stale_at_record")

    def test_missing_future_and_unavailable(self):
        self.assertEqual(assess(PATH, raw(source=None))["freshnessStatus"], "unknown_source_timestamp")
        self.assertEqual(assess(PATH, raw(source="2026-12-19 09:50:01"))["freshnessStatus"], "future_or_wrong_day_source")
        self.assertEqual(assess(PATH, raw(status="held", odds={}))["freshnessStatus"], "unavailable")

    def test_wrong_date_and_late(self):
        self.assertEqual(assess(PATH, raw(source="2026-12-18 09:50:00"))["freshnessStatus"], "wrong_day_source")
        r = assess(PATH, raw(receipt="2026-12-19T10:01:00+09:00", source="2026-12-19 09:59:00"))
        self.assertEqual(r["timingStatus"], "after_post")
        self.assertFalse(r["qualityOnlyPass"])

    def test_real_recorded_stage_not_stage_label(self):
        for time, stage in (("09:30:00", "T30"), ("09:40:00", "T20"), ("09:50:00", "T10"),
                            ("09:55:00", "other_pre_post")):
            r = assess(PATH, raw(receipt="2026-12-19T"+time+"+09:00"))
            self.assertEqual(r["stage"], stage)

    def test_bad_clock_and_identity(self):
        self.assertEqual(assess(PATH, raw(recorded="2026-12-19T09:49:59+09:00"))["freshnessStatus"], "invalid_record_clock")
        with self.assertRaises(ValueError):
            assess(PATH, raw(raceid="202606050102"))

    def test_ledger_idempotent_and_distinct_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = raw()
            row = assess(PATH, original)
            a = archive_observation(tmp, row, original)
            before = a.read_bytes()
            self.assertEqual(archive_observation(tmp, row, original), a)
            self.assertEqual(a.read_bytes(), before)
            new = raw(source="2026-12-19 09:20:01")
            b = archive_observation(tmp, assess(PATH, new), new)
            self.assertNotEqual(a, b)
            self.assertEqual(len(list(Path(tmp).rglob("*.json"))), 2)
            self.assertEqual(a.read_bytes(), before)

    def test_tampered_ledger_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = raw()
            row = assess(PATH, original)
            target = archive_observation(tmp, row, original)
            target.write_text("tampered")
            with self.assertRaisesRegex(ValueError, "collision"):
                archive_observation(tmp, row, original)

    def test_forged_metadata_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = raw()
            row = assess(PATH, original)
            row["stage"] = "T20"
            with self.assertRaisesRegex(ValueError, "metadata"):
                archive_observation(tmp, row, original)


if __name__ == "__main__":
    unittest.main()
