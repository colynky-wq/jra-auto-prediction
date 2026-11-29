"""Offline regressions: result collection must not require live predictions."""
from datetime import datetime, timedelta
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import build_result_data_live as live

DATE = "20261129"
DAY = "2026-11-29"
RID = "202605050801"
RID2 = "202605050802"


def schedule(rid=RID, start="09:30"):
    return {"race_id": rid, "venue": "東京", "race_no": int(rid[-2:]),
            "start_time": start, "race_name": "未勝利", "surface": "芝", "distance": 1600}


def official(rid=RID):
    return pd.DataFrame([
        {"raceID": rid, "number": 1, "resultHorseName": "甲", "finish": 2, "resultStatus": "確定"},
        {"raceID": rid, "number": 2, "resultHorseName": "乙", "finish": 1, "resultStatus": "確定"},
        {"raceID": rid, "number": 3, "resultHorseName": "丙", "finish": None, "resultStatus": "取消"},
    ])


class IndependentResultTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.results = self.root / "ResultData.json"
        self.predictions = self.root / "RaceData.json"
        self.archive = self.root / "reports" / DATE / "ResultData.json"
        self.enterContext(patch.multiple(live, TARGET_DATE8=DATE,
                          RACEDATA_PATH=self.predictions, RESULTDATA_PATH=self.results,
                          REPORTS_DIR=self.root / "reports"))
        self.enterContext(patch.dict(live.os.environ, {}))
        self.enterContext(patch.object(live.agg, "TARGET_DATE8", DATE))
        self.clock = self.enterContext(patch.object(live, "datetime", wraps=datetime))
        self.clock.now.return_value = datetime(2026, 11, 29, 18, 0, tzinfo=live.JST)
        self.fetch = self.enterContext(patch.object(live, "fetch_independent_schedule", return_value=[schedule()]))
        self.table = self.enterContext(patch.object(live.agg, "fetch_result_table", return_value=official()))

    def test_missing_prediction_file_still_publishes_official_results(self):
        live.main()
        rows = json.loads(self.archive.read_text())
        self.assertEqual(rows, json.loads(self.results.read_text()))
        self.assertEqual(rows[0]["fieldSize"], 3)
        self.assertEqual(rows[0]["resultCollectionSource"], "independent_schedule_jra_result")
        self.assertFalse(self.predictions.exists())
        self.table.assert_called_once_with(RID)

    def test_receipt_is_staged_outside_checkout_before_archive_write(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.dict(live.os.environ, {"KEIBAAI_RESULT_OUTBOX": str(folder)}):
            with patch.object(live, "write_json", side_effect=OSError("checkout write failed")):
                with self.assertRaises(OSError):
                    live.main()
        pending = list((folder / DATE).glob("*.json"))
        self.assertEqual(len(pending), 1)
        self.assertEqual(json.loads(pending[0].read_text())["raceID"], RID)

    def test_prediction_subset_does_not_filter_official_field(self):
        self.predictions.write_text(json.dumps([{"raceDate": DAY, "raceID": RID,
                                                "horses": [{"number": 1}]}]))
        live.main()
        self.assertEqual(len(json.loads(self.archive.read_text())[0]["horses"]), 3)

    def test_corrupt_prediction_does_not_block_results(self):
        self.predictions.write_text("not JSON")
        live.main()
        self.assertTrue(self.archive.exists())

    def test_schedule_archive_fallback_and_no_prediction(self):
        self.archive.parent.mkdir(parents=True)
        (self.archive.parent / "PaceRecordingSchedule.json").write_text(json.dumps({
            "raceDate": DAY, "races": [{"raceDate": DAY, "raceID": RID,
            "venue": "東京", "raceNumber": 1, "startTime": "09:30"}]}))
        self.fetch.side_effect = RuntimeError("schedule unavailable")
        live.main()
        self.assertTrue(self.archive.exists())

    def test_future_and_unfinished_results_are_not_saved(self):
        self.clock.now.return_value = datetime(2026, 11, 29, 9, 31, tzinfo=live.JST)
        live.main()
        self.table.assert_not_called()
        self.assertFalse(self.archive.exists())
        self.clock.now.return_value = datetime(2026, 11, 29, 18, 0, tzinfo=live.JST)
        d = official()
        d.loc[1, "finish"] = None
        d.loc[1, "resultStatus"] = "不明"
        self.table.return_value = d
        live.main()
        self.assertFalse(self.archive.exists())

    def test_wrong_race_identity_is_rejected(self):
        self.table.return_value = official(RID2)
        live.main()
        self.assertFalse(self.archive.exists())

    def test_missing_middle_horse_is_not_promoted(self):
        self.table.return_value = official().iloc[[0, 2]]
        live.main()
        self.assertFalse(self.archive.exists())

    def test_one_failed_result_does_not_stop_another(self):
        self.fetch.return_value = [schedule(), schedule(RID2, "10:00")]
        self.table.side_effect = [RuntimeError("not ready"), official(RID2)]
        live.main()
        self.assertEqual([r["raceID"] for r in json.loads(self.archive.read_text())], [RID2])

    def test_historical_recovery_preserves_newer_root(self):
        self.results.write_text(json.dumps([{"raceDate": "2026-11-30", "raceID": RID2}]))
        before = self.results.read_bytes()
        live.main()
        self.assertTrue(self.archive.exists())
        self.assertEqual(self.results.read_bytes(), before)

    def test_no_schedule_never_invents_races_from_predictions(self):
        self.fetch.return_value = []
        self.predictions.write_text(json.dumps([{"raceDate": DAY, "raceID": RID}]))
        live.main()
        self.table.assert_not_called()
        self.assertFalse(self.archive.exists())


if __name__ == "__main__":
    unittest.main()
