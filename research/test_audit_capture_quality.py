from pathlib import Path
import json
import tempfile
import unittest
from audit_capture_quality import audit, STALE

DAY = "2026-12-13"
RID = "202609050401"
OTHER = "202609050402"
SHA = "a" * 40


class AuditQualityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.a = {"generatedAtJST": "2026-12-13T18:00:00+09:00",
                  "aligned": {"racesObserved": 1, "matchedResultRaces": 0},
                  "quality": {"missingCaptureCount": 1, "invalidCaptureCount": 0,
                              "resultExclusions": [{"reason": "entrant_changed"}],
                              "issues": [{"code": "capture_missing_after_window",
                                          "raceDate": DAY, "raceID": OTHER},
                                         {"code": "settlement_integrity",
                                          "raceDate": DAY, "raceID": RID},
                                         {"code": "schedule_integrity",
                                          "detail": "reports/20261213/PaceRecordingSchedule.json: 2件は予定時刻後の観測のため事前予定の根拠から除外しました。"}]}}
        self.p = {"generatedAtJST": "2026-12-13T19:00:00+09:00",
                  "races": [{"raceDate": DAY, "raceID": OTHER,
                             "recordingState": "saved", "issues": [STALE, STALE]}]}
        self.write_projections()
        self.write("reports/20261213/portfolio_live10/" + RID + ".json",
                   {"prediction": {"raceDate": DAY, "raceID": RID, "startTime": "10:00"}})
        self.write("reports/20261213/ResultData.json",
                   [{"raceDate": DAY, "raceID": RID, "startTime": "10:01",
                     "horses": [{"finishPosition": None, "resultStatus": "中止"}]}])

    def write(self, path, data):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data), encoding="utf-8")

    def write_projections(self):
        self.write("AlignedPortfolioReview.json", self.a)
        self.write("PaceRecordingStatus.json", self.p)

    def test_pace_saved_does_not_reduce_formal_missing(self):
        result = audit(self.root, SHA)
        self.assertEqual(result["issueCount"], 3)
        self.assertEqual(result["formalMissingCount"], 1)
        self.assertEqual(result["staleAttemptEvidenceCount"], 1)
        self.assertEqual(result["missingByDate"][DAY]["paceStates"], {"saved": 1})
        self.assertEqual(result["excludedScheduleObservationCount"], 2)
        self.assertEqual(result["separateResultExclusionCodes"], {"entrant_changed": 1})
        self.assertFalse(result["formalEligibilityChanged"])

    def test_timing_mismatch_quarantined_even_with_nonfinisher(self):
        s = audit(self.root, SHA)["settlementDiagnostics"][0]
        self.assertEqual(s["reason"], "start_time_mismatch")
        self.assertEqual(s["explicitNonfinishCount"], 1)
        self.assertEqual(s["disposition"], "quarantined")

    def test_missing_unknown_not_stale(self):
        self.p["races"] = []
        self.write_projections()
        r = audit(self.root, SHA)
        self.assertEqual(r["staleAttemptEvidenceCount"], 0)
        self.assertEqual(r["missingByDate"][DAY]["paceStates"], {"not_indexed": 1})
        self.assertEqual(r["missingByDate"][DAY]["archiveCoverage"], "not_audited")

    def test_duplicate_projection_fails_closed(self):
        self.p["races"] *= 2
        self.write_projections()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            audit(self.root, SHA)

    def test_inconsistent_missing_count_fails_closed(self):
        self.a["quality"]["missingCaptureCount"] = 0
        self.write_projections()
        with self.assertRaisesRegex(ValueError, "missing count"):
            audit(self.root, SHA)

    def test_complete_archive_candidate_never_implies_recovered(self):
        arc = {"mode": "read_only_archive_integrity", "date8": "20261213",
               "archives": [{"sameArchiveCompleteFormalFileSets": [OTHER, RID]}],
               "failedArchives": [], "badBlobCountTotal": 0,
               "pendingFilesTotalAcrossArchives": 1, "verifiedUniquePaths": 8,
               "completePendingFileSetsForStrictReview": [OTHER]}
        r = audit(self.root, SHA, [arc])
        self.assertEqual(r["archiveAudits"][0]["completeFileSetsOverlappingFormalMissing"], 1)
        self.assertEqual(r["archiveAudits"][0]["pendingCompleteSetsOverlappingFormalMissing"], 1)
        self.assertFalse(r["archiveAudits"][0]["recoveryConfirmed"])
        self.assertFalse(r["recoveryAttempted"])
        self.assertEqual(r["formalMissingCount"], 1)


if __name__ == "__main__":
    unittest.main()
