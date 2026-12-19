import unittest
import hashlib
import base64
import gzip
import json
from pathlib import Path
from jra_access_health import audit, job_evidence

D="2026-12-19";R="202607040501";R2="202607040502"
T="2026-12-19T00:33:02.9313705Z"
def fixture(marker=None):
    return {"day":D,"sourceCommit":"fixture","blobSHAs":{},
            "paceAsOf":D+" 19:49:19","alignedAsOf":D+"T16:20:02+09:00",
            "schedule":[{"raceID":R,"raceDate":D}],
            "pace":[{"raceID":R,"raceDate":D,"recordingState":"missing",
                     "issues":["単勝オッズの提供元更新時刻が30分を超えた試行がありました。"]}],
            "result":[{"raceID":R,"raceDate":D,"resultCollectionSource":"independent_schedule_jra_result",
                        "raceLapValidated":True,"raceLapSource":"JRA official race-level sectionals"},
                       {"raceID":R2,"raceDate":D,"resultCollectionSource":"independent_schedule_jra_result"}],
            "formalMissingIDs":[R],"refusalMarker":marker}
def job(*messages):
    return {"jobID":1,"runID":2,"lines":[T+" "+m for m in messages]}

class AuditTest(unittest.TestCase):
    def test_result_success_does_not_prove_access_restored(self):
        r=audit(fixture(),[])
        self.assertFalse(r["accessRestorationDemonstrated"])
        self.assertEqual(r["accessStatus"],"no_refusal_in_supplied_evidence_access_unverified")
        self.assertEqual(r["resultProjection"]["resultRaceCount"],2)
        self.assertTrue(r["formalProjection"]["allRetainedScheduleRacesMarkedMissing"])
    def test_mandatory_refusal_separate_from_result(self):
        m={"raceDate":D,"raceID":R,"reason":"jra_navigation_access_restricted_http_403"}
        r=audit(fixture(m),[job(f"JRA_ACCESS_RESTRICTED_STOP {R} JRAEntryAccessRestricted {m['reason']}")])
        self.assertEqual(r["accessStatus"],"refusal_observed_not_resolved")
        self.assertEqual(r["refusalMarkerScope"],"mandatory_entry_navigation")
        self.assertEqual(len(r["refusalLogEvidence"]),1)
        self.assertEqual(r["resultProjection"]["resultRaceCount"],2)
    def test_optional_endpoint_distinction(self):
        m={"raceDate":D,"raceID":R,"reason":"jra_odds_access_restricted_http_403"}
        r=audit(fixture(m),[job(f"JRA_ACCESS_RESTRICTED_STOP {R} JRAAccessRestricted {m['reason']}")])
        self.assertEqual(r["refusalMarkerScope"],"optional_odds_endpoint")
        self.assertEqual(len(r["refusalLogEvidence"]),1)
    def test_stale_events_dedup_and_not_unique_race_count(self):
        l=f"RESILIENT_TRIGGER_RETRY {R} FORMAL WinOddsFreshnessError: win_odds_source_stale_over_30m"
        k=f"RESILIENT_TRIGGER_RETRY {R} LATE_RECOVERY WinOddsFreshnessError: win_odds_source_stale_over_30m"
        j=job(l,l,k)
        j["lines"].append("2026-12-19T00:33:03Z "+l)
        out=audit(fixture(),[j])
        self.assertEqual(out["logSummary"]["counts"]["stale_retry_log_events"],3)
        self.assertEqual(out["logSummary"]["distinctStaleRetryRaces"],1)
        self.assertEqual(out["logSummary"]["counts"]["stale_retry_formal"],2)
    def test_late_success_not_formal(self):
        r=audit(fixture(),[job(f"RESILIENT_TRIGGER_SUCCESS {R} LATE_RECOVERY")])
        self.assertEqual(r["logSummary"]["successfulCaptureLogEvidence"][0]["phase"],"LATE_RECOVERY")
        self.assertEqual(r["formalProjection"]["missingCount"],1)
    def test_previous_jst_day_ignored(self):
        j=job()
        j["lines"]=["2026-12-18T14:59:59Z JRA_ACCESS_RESTRICTED_STOP "+R+" JRAEntryAccessRestricted jra_navigation_access_restricted_http_403"]
        self.assertFalse(job_evidence(j,D)["refusalLogEvidence"])
    def test_prior_stop_is_not_new_request_or_success(self):
        r=audit(fixture(),[job("JRA_ACCESS_RESTRICTED_PRIOR_SAME_DAY; formal capture blocked")])
        self.assertEqual(r["accessStatus"],"prior_refusal_stop_observed_not_resolved")
        self.assertFalse(r["refusalLogEvidence"])
    def test_duplicate_jobs_rejected(self):
        with self.assertRaises(ValueError):audit(fixture(),[job(),job()])
    def test_out_of_schedule_missing_held(self):
        f=fixture();f["formalMissingIDs"].append(R2)
        with self.assertRaises(ValueError):audit(f,[])
    def test_retained_log_extract_reproduces_recorded_counts(self):
        root=Path(__file__).parent
        sources=(root/"fixtures/jra_access_health_20261219_sources.json").read_bytes()
        jobs=gzip.decompress(base64.b64decode((root/"fixtures/jra_access_health_20261219_job_lines.json.gz.b64").read_text().strip(),validate=True))
        expected=json.loads((root/"JRAAccessHealth20261219.json").read_text())
        self.assertEqual(expected["inputExtractSHA256"],
                         {"sources":hashlib.sha256(sources).hexdigest(),"selectedJobLines":hashlib.sha256(jobs).hexdigest()})
        got=audit(json.loads(sources),json.loads(jobs))
        self.assertEqual(got,{k:v for k,v in expected.items() if k!="inputExtractSHA256"})
        self.assertEqual(got["logSummary"]["counts"]["stale_retry_log_events"],1342)
        self.assertEqual(got["logSummary"]["distinctStaleRetryRaces"],34)
        self.assertEqual(got["formalProjection"]["missingCount"],35)
    def test_scope_mismatch_does_not_assert_roster_complete(self):
        f=fixture();f["pace"]=[]
        r=audit(f,[])
        self.assertFalse(r["schedule"]["paceRosterMatchesSchedule"])

if __name__=="__main__":
    unittest.main()
