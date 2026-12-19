import base64,unittest,tempfile
from pathlib import Path
from odds_observation_quality import assess,archive_observation
from odds_timing_provenance import clock_row,summarize,audit
from test_odds_observation_quality import PATH,raw

def entry(data):
    return {"metadata":assess(PATH,data),"originalBytesBase64":base64.b64encode(data).decode()}

class TestTiming(unittest.TestCase):
    def test_reported_source_and_receipt_clocks_distinct(self):
        row=clock_row(entry(raw(source="2026-12-19 08:56:00",receipt="2026-12-19T09:50:00+09:00")))
        self.assertEqual(row["sourceReportedMinutesBeforePost"],64)
        self.assertEqual(row["receiptMinutesBeforePost"],10)
        self.assertEqual(row["sourceReportedAgeAtReceiptMinutes"],54)
        self.assertFalse(row["earlyAvailabilityProven"])
    def test_true_t30_does_not_infer_independent_source_validation(self):
        row=clock_row(entry(raw(source="2026-12-19 09:29:00",receipt="2026-12-19T09:30:00+09:00")))
        self.assertEqual(row["recordedStage"],"T30")
        self.assertEqual(row["receiptMinutesBeforePost"],30)
        self.assertEqual(row["sourceReportedAgeAtReceiptMinutes"],1)
        self.assertFalse(row["formalEligibilityDetermined"])
    def test_unavailable_and_future_are_not_used_as_source_clock(self):
        for data in (raw(status="held",odds={}),raw(source="2026-12-19 09:51:00"),raw(source=None)):
            row=clock_row(entry(data))
            self.assertIsNone(row["sourceReportedMinutesBeforePost"])
    def test_duplicate_original_versions_held(self):
        with tempfile.TemporaryDirectory() as d:
            for data in (raw(),raw(source="2026-12-19 09:20:01")):
                archive_observation(d,assess(PATH,data),data)
            with self.assertRaises(ValueError):audit(d)
    def test_forged_timestamp_metadata_held(self):
        e=entry(raw())
        e["metadata"]["sourceUpdatedAtReported"]="2026-12-19 09:49:59"
        with self.assertRaises(ValueError):clock_row(e)
    def test_same_race_pool_counts_not_independent(self):
        r=clock_row(entry(raw()))
        a=summarize([r,{**r,"betType":"place"}])
        self.assertEqual(a["groups"]["all_pools"]["records"],2)
        self.assertEqual(a["racesWithSourceClock"],1)
        self.assertFalse(a["earlyAvailabilityProven"])
    def test_empty_input_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):audit(d)

if __name__=="__main__":
    unittest.main()
