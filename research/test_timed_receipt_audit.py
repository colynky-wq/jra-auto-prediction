from datetime import datetime, timedelta
from hashlib import sha1
from pathlib import Path
from urllib.error import HTTPError
import json
import tempfile
import subprocess
import unittest

from timed_receipt_audit import audit
from timed_odds_observation import (
    JST, atomic_first, collect_due, make_claim, make_receipt, relpath,
)

DAY="20261219"
RID="202606050101"
START=datetime(2026,12,19,10,0,tzinfo=JST)
RACE={"race_id":RID,"start_time":"10:00","surface":"芝","race_name":"fixture"}

def fixture(times=((RID,START),), observed=START-timedelta(hours=2)):
    doc={"schemaVersion":1,"raceDate":"2026-12-19","observedAtJST":observed.isoformat(),
         "races":[{"raceDate":"2026-12-19","raceID":rid,
                   "startTime":post.strftime("%H:%M"),"scheduledPostJST":post.isoformat()}
                  for rid,post in times]}
    raw=json.dumps(doc,ensure_ascii=False)
    body=raw.encode()
    return {"day":DAY,"raw":raw,"blobSha":sha1(b"blob "+str(len(body)).encode()+b"\0"+body).hexdigest()}

def response(stamp="2026-12-19 09:25:00"):
    return json.dumps({"status":"middle","data":{"official_datetime":stamp,
                      "odds":{"1":{"01":["2.5"]}}}}).encode()

class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def run_audit(self,source=None,at=None,**kw):
        return audit(self.root,source or fixture(),at or START,
                     snapshot_label="synthetic",**kw)

    def row(self,r,stage="T30",rid=RID):
        return next(x for x in r["records"] if x["raceID"]==rid and x["stage"]==stage)

    def write(self,item,kind,rid=RID,stage="T30",pool="win"):
        path=self.root/relpath(DAY,rid,stage,pool,kind)
        atomic_first(path,item)
        return path

    def capture(self,stamp=None,fetch=None):
        return collect_due(self.root,DAY,[RACE],
           clock=lambda:START-timedelta(minutes=30),
           fetch=fetch or (lambda *a:response(stamp or "2026-12-19 09:25:00")),enabled=True)

    def test_disabled_and_unknown_are_not_missing_failures(self):
        disabled=self.row(self.run_audit(pilot_state="disabled"))
        self.assertEqual(disabled["absentDisposition"],"not_expected_pilot_disabled")
        unknown=self.row(self.run_audit())
        self.assertEqual(unknown["absentDisposition"],"pilot_state_unknown")
        self.assertEqual(unknown["recordStatus"],"absent_in_snapshot")

    def test_enabled_and_late_schedule_explained_only_as_consistent(self):
        r=self.row(self.run_audit(fixture(observed=START-timedelta(minutes=26)),pilot_state="enabled"))
        self.assertEqual(r["planningStatus"],"first_schedule_observed_after_request_window")
        self.assertEqual(r["absentDisposition"],"planning_constraint_consistent_with_absence")

    def test_enabled_and_protected_window_separate(self):
        # Other race 12 minutes after the target T30 start protects it.
        other="202606050102"; source=fixture(((RID,START),(other,START-timedelta(minutes=21))))
        r=self.row(self.run_audit(source,pilot_state="enabled"))
        self.assertEqual(r["planningStatus"],"entire_available_window_protected_under_first_schedule")
        self.assertEqual(r["absentDisposition"],"planning_constraint_consistent_with_absence")

    def test_unexplained_absence_only_after_window_and_enabled(self):
        a=self.row(self.run_audit(at=START-timedelta(minutes=55),pilot_state="enabled"))
        self.assertEqual(a["absentDisposition"],"not_due_or_window_open")
        b=self.row(self.run_audit(pilot_state="enabled"))
        self.assertEqual(b["absentDisposition"],"unexplained_absence_in_supplied_snapshot")

    def test_fresh_receipt_not_promoted_to_verified_data(self):
        self.capture()
        r=self.run_audit(pilot_state="enabled")
        row=self.row(r)
        self.assertEqual(row["recordStatus"],"structurally_valid_receipt")
        self.assertEqual(row["sourceFreshnessStatus"],"fresh_timestamp_only")
        self.assertEqual(row["coverageStatus"],"not_independently_verified")
        self.assertFalse(r["formalEligibilityDetermined"])
        self.assertIsNone(row["absentDisposition"])

    def test_stale_receipt_kept_distinct(self):
        self.capture(stamp="2026-12-19 08:50:00")
        r=self.row(self.run_audit(pilot_state="enabled"))
        self.assertEqual(r["sourceFreshnessStatus"],"stale")
        self.assertEqual(r["sourceTransportStatus"],"received")

    def test_refusal_preserved_and_later_absence_distinguished(self):
        def refusal(*a):
            raise HTTPError("https://example.invalid",403,"fixture",{},None)
        self.capture(fetch=refusal)
        r=self.row(self.run_audit(pilot_state="enabled"))
        self.assertEqual(r["sourceTransportStatus"],"provider_access_refused")
        self.assertEqual(r["sourceFreshnessStatus"],"unavailable")
        report=self.run_audit(pilot_state="enabled")
        later=self.row(report,stage="T20")
        self.assertEqual(later["absentDisposition"],"prior_stop_evidence_consistent_with_absence")
        self.assertEqual(later["priorStopEvidence"][0]["kind"],"provider_refusal")

    def test_timeout_is_failure_but_not_provider_refusal_signal(self):
        def timeout(*a):
            raise subprocess.TimeoutExpired("fixture",8)
        self.capture(fetch=timeout)
        report=self.run_audit(pilot_state="enabled")
        self.assertEqual(self.row(report)["sourceTransportStatus"],"transport_timeout")
        self.assertEqual(report["stopSignalsInSuppliedSnapshot"],[])
        self.assertEqual(self.row(report,stage="T20")["absentDisposition"],
                         "unexplained_absence_in_supplied_snapshot")

    def test_claim_without_receipt_and_orphan_separated(self):
        c=make_claim(DAY,RACE,"T30","win",START-timedelta(minutes=30))
        cp=self.write(c,"claim")
        self.assertEqual(self.row(self.run_audit())["recordStatus"],"claim_without_receipt")
        report=self.run_audit(pilot_state="enabled")
        self.assertEqual(self.row(report,stage="T20")["absentDisposition"],
                         "prior_stop_evidence_consistent_with_absence")
        cp.unlink()
        r=make_receipt(c,START-timedelta(minutes=30),START-timedelta(minutes=30),response(),"received")
        self.write(r,"receipt")
        self.assertEqual(self.row(self.run_audit())["recordStatus"],"receipt_without_claim")

    def test_different_valid_claims_do_not_pair(self):
        t=START-timedelta(minutes=30)
        first=make_claim(DAY,RACE,"T30","win",t)
        second=make_claim(DAY,RACE,"T30","win",t+timedelta(seconds=1))
        self.write(first,"claim")
        self.write(make_receipt(second,t+timedelta(seconds=1),t+timedelta(seconds=1),
                                response(),"received"),"receipt")
        self.assertEqual(self.row(self.run_audit())["recordStatus"],"claim_receipt_mismatch")

    def test_schedule_change_retained_without_rewrite(self):
        self.capture()
        r=self.row(self.run_audit(fixture(((RID,START+timedelta(minutes=1)),))))
        self.assertEqual(r["recordStatus"],"schedule_differs_from_first_observation")

    def test_guard_conflict_not_counted_as_valid(self):
        self.capture()
        source=fixture(((RID,START),("202606050102",START-timedelta(minutes=21))))
        r=self.run_audit(source)
        self.assertEqual(self.row(r)["recordStatus"],"hold_first_schedule_consistency")
        self.assertTrue(self.row(r)["guardConflictUnderFirstSchedule"])
        self.assertEqual(r["counts"]["T30"]["freshness"],{})

    def test_future_or_tampered_receipt_held(self):
        path=self.capture()
        cutoff=START-timedelta(minutes=31)
        self.assertEqual(self.row(self.run_audit(at=cutoff))["recordStatus"],"evidence_after_audit_cutoff")
        obj=json.loads(path.read_bytes());obj["quality"]["freshnessStatus"]="changed"
        path.write_text(json.dumps(obj))
        self.assertEqual(self.row(self.run_audit())["recordStatus"],"invalid_record")

    def test_disabled_with_evidence_reported_as_conflict_and_extra_path_separate(self):
        self.capture()
        path=self.root/"reports"/DAY/"timed_odds_observations_v1"/"unknown.json"
        path.write_text("{}")
        r=self.run_audit(pilot_state="disabled")
        self.assertEqual(r["expectedSlots"],2)
        self.assertEqual(r["pilotStatusConflictCount"],1)
        self.assertEqual(len(r["unregisteredJsonPaths"]),1)
        self.assertTrue(self.row(r)["pilotStatusConflict"])

    def test_early_audit_before_schedule_obs_rejected(self):
        with self.assertRaises(ValueError):
            self.run_audit(at=START-timedelta(hours=3))

if __name__=="__main__":
    unittest.main()
