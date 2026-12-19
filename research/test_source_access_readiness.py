import base64,gzip,json,unittest
from pathlib import Path
from source_access_readiness import assess,replay_stale_log_events,REQUIRED_DATA_LAB

ROOT=Path(__file__).parent
AUDIT=json.loads((ROOT/"JRAAccessHealth20261219.json").read_text())
JOBS=json.loads(gzip.decompress(base64.b64decode((ROOT/"fixtures/jra_access_health_20261219_job_lines.json.gz.b64").read_text().strip(),validate=True)))

class TestReadiness(unittest.TestCase):
    def test_actual_user_no_windows_has_no_ready_route(self):
        r=assess({"owned_windows_pc":False,"private_domestic_windows_cloud_approved":False},AUDIT)
        self.assertEqual(r["routes"]["data_lab_local"]["state"],"runtime_unavailable_or_not_approved")
        self.assertEqual(r["routes"]["data_lab_private_cloud"]["state"],"runtime_unavailable_or_not_approved")
        self.assertEqual(r["routes"]["jra_official_web"]["state"],"hold_refusal_observed")
        self.assertEqual(r["routes"]["existing_alternative"]["state"],"hold_stale_and_permission_unverified")
        self.assertFalse(r["sourceAccessRestored"])
    def test_windows_without_permission_is_not_ready(self):
        r=assess({"owned_windows_pc":True},AUDIT)
        self.assertEqual(r["routes"]["data_lab_local"]["state"],"prerequisites_unverified")
        self.assertFalse(r["liveCollectionAuthorizedByThisAssessment"])
    def test_all_declarations_not_automatic_authorization(self):
        f={name:True for name in REQUIRED_DATA_LAB}
        f["owned_windows_pc"]=True
        r=assess(f,AUDIT)
        self.assertEqual(r["routes"]["data_lab_local"]["state"],"declared_ready_for_separate_manual_validation")
        self.assertFalse(r["sourceAccessRestored"])
        self.assertFalse(r["formalEligibilityDetermined"])
    def test_cloud_unapproved_even_with_other_prerequisites(self):
        f={name:True for name in REQUIRED_DATA_LAB}
        f["private_domestic_windows_cloud_approved"]=False
        r=assess(f,AUDIT)
        self.assertEqual(r["routes"]["data_lab_private_cloud"]["state"],"runtime_unavailable_or_not_approved")
        self.assertFalse(r["routes"]["data_lab_private_cloud"]["providerSupportsCloudRuntime"])
    def test_missing_evidence_not_health(self):
        r=assess({}, {})
        self.assertEqual(r["routes"]["jra_official_web"]["state"],"access_unverified")
        self.assertFalse(r["sourceAccessRestored"])
    def test_type_invalid(self):
        with self.assertRaises(ValueError):assess({"owned_windows_pc":"yes"},AUDIT)
    def test_actual_log_reconciliation(self):
        r=replay_stale_log_events(JOBS,AUDIT["day"])
        self.assertEqual(r["originalStaleRetryLogEvents"],1342)
        self.assertEqual(r["distinctRaces"],34)
        self.assertEqual([x["selectedHistoricalLogEvents"] for x in r["scenarios"]],[461,238,136])
        self.assertFalse(r["actualRequestsMeasured"])
        self.assertFalse(r["futureCaptureSuccessEstimated"])
        for x in r["scenarios"]:
            self.assertEqual(x["selectedHistoricalLogEvents"]+x["omittedHistoricalLogEvents"],1342)
            self.assertEqual(x["distinctRacesRetainingAtLeastOneLogEvent"],34)
    def test_duplicate_job_refused(self):
        with self.assertRaises(ValueError):replay_stale_log_events([JOBS[0],JOBS[0]],AUDIT["day"])
    def test_empty_logs_not_success(self):
        r=replay_stale_log_events([],AUDIT["day"])
        self.assertEqual(r["originalStaleRetryLogEvents"],0)
        self.assertFalse(r["futureCaptureSuccessEstimated"])
    def test_invalid_spacing(self):
        with self.assertRaises(ValueError):replay_stale_log_events(JOBS,AUDIT["day"],(0,))

if __name__=="__main__":
    unittest.main()
