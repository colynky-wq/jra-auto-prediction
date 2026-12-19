from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
import json
import tempfile
import subprocess
from unittest.mock import patch
import unittest
from timed_odds_observation import (collect_due, choose_due, make_claim, atomic_first,
                                    relpath, validate_record, digest, source_blocked, coverage_report)
from live_bundle_publisher import Outbox, PublishError
from test_live_bundle_publisher import command, ControlledGit

JST=timezone(timedelta(hours=9)); DAY="20261220"
RACE={"race_id":"202609050501","start_time":"10:00","surface":"ダ","race_name":"fixture"}


def at(hour, minute, second=0):
    return datetime(2026,12,20,hour,minute,second,tzinfo=JST)


def payload(when="2026-12-20 09:25:00", rid=None, pool="1"):
    p={"status":"middle","data":{"official_datetime":when,"odds":{pool:{"01":["2.5"]}}}}
    if rid is not None:p["race_id"]=rid
    return json.dumps(p,separators=(",",":")).encode()


class Clock:
    def __init__(self,now):self.now=now
    def __call__(self):return self.now


class TimedObservationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.c=Clock(at(9,30));self.calls=[]
    def fetch(self,rid,pool):
        self.calls.append((rid,pool));return payload()
    def run_capture(self,**kwargs):
        return collect_due(self.root,DAY,[RACE],clock=self.c,fetch=kwargs.pop("fetch",self.fetch),
                           enabled=kwargs.pop("enabled",True),**kwargs)
    def read(self,path):
        return validate_record(path.relative_to(self.root).as_posix(), path.read_bytes(),DAY)

    def test_disabled_never_requests(self):
        self.assertIsNone(self.run_capture(enabled=False))
        self.assertEqual(self.calls,[])
        self.assertEqual(list(self.root.rglob("*.json")),[])

    def test_two_stages_preserve_original_and_no_repeated_request(self):
        a=self.run_capture();before=a.read_bytes()
        self.assertEqual(self.read(a)["quality"]["timingStatus"],"inside_window")
        self.assertFalse(self.read(a)["eligibleForFormalValidation"])
        self.assertEqual(self.read(a)["sourceRawSha256"],digest(payload()))
        self.assertIsNone(self.run_capture())
        self.c.now=at(9,40)
        b=self.run_capture()
        self.assertNotEqual(a,b)
        self.assertEqual(self.read(b)["claim"]["stage"],"T20")
        self.assertEqual(a.read_bytes(),before)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(len(list(self.root.rglob("*.json"))),4)

    def test_missed_window_and_formal_intrusion(self):
        self.c.now=at(9,35);self.assertIsNone(self.run_capture())
        self.c.now=at(9,50);self.assertIsNone(self.run_capture())
        self.assertFalse(self.calls)

    def test_late_receipt_is_diagnostic_only(self):
        def delayed(rid,pool):
            self.c.now=at(9,33);return payload()
        path=self.run_capture(fetch=delayed)
        r=self.read(path)
        self.assertEqual(r["quality"]["timingStatus"],"outside_window")
        self.assertFalse(r["eligibleForFormalValidation"])

    def test_source_stale_future_missing_and_exact_threshold(self):
        for i,(when,status) in enumerate((("2026-12-20 08:59:59","stale"),
                    ("2026-12-20 09:30:01","future_timestamp"),
                    (None,"invalid_or_unavailable_source"),
                    ("2026-12-20 09:00:00","fresh_timestamp_only"))):
            race={**RACE,"race_id":f"20260905050{i+2}"}
            p=collect_due(self.root,DAY,[race],clock=self.c,fetch=lambda *a: payload(when),
                          enabled=True)
            self.assertEqual(self.read(p)["quality"]["freshnessStatus"],status)
            self.assertEqual(self.read(p)["quality"]["coverageStatus"],"not_independently_verified")

    def test_explicit_identity_mismatch(self):
        p=self.run_capture(fetch=lambda *a:payload(rid="202609050599"))
        self.assertEqual(self.read(p)["quality"]["sourceIdentityStatus"],"explicit_identity_mismatch")

    def test_protect_other_race_and_worker_deadline(self):
        other={**RACE,"race_id":"202609050502","start_time":"09:42"}
        self.assertIsNone(choose_due(self.root,DAY,[RACE,other],self.c.now))
        self.assertIsNone(self.run_capture(worker_deadline=self.c.now+timedelta(seconds=5)))
        self.assertFalse(self.calls)

    def test_refusal_stops_additional_requests(self):
        def refused(*a):
            self.calls.append(a)
            raise HTTPError("https://example.invalid",403,"fixture",{},None)
        path=self.run_capture(fetch=refused)
        self.assertEqual(self.read(path)["transportStatus"],"provider_access_refused")
        self.assertEqual(self.read(path)["httpStatus"],403)
        self.c.now=at(9,40)
        self.assertIsNone(self.run_capture())
        self.assertEqual(len(self.calls),1)
        self.assertTrue(source_blocked(self.root,DAY))

    def test_crash_claim_without_receipt_blocks_retries(self):
        c=make_claim(DAY,RACE,"T30","win",self.c.now)
        p=self.root/relpath(DAY,RACE["race_id"],"T30","win","claim")
        self.assertTrue(atomic_first(p,c))
        self.assertFalse(atomic_first(p,c))
        self.c.now=at(9,40)
        self.assertIsNone(self.run_capture())
        self.assertTrue(source_blocked(self.root,DAY))

    def test_failed_transport_retains_receipt_and_does_not_retry_same_stage(self):
        def failed(*a):raise OSError("fixture")
        p=self.run_capture(fetch=failed)
        self.assertEqual(self.read(p)["transportStatus"],"transport_failure")
        self.assertIsNone(self.run_capture())
        self.assertFalse(source_blocked(self.root,DAY))

    def test_clock_movement_after_claim_does_not_request(self):
        import timed_odds_observation as observer
        original=observer.atomic_first
        def slow_commit(path, item):
            result=original(path,item)
            if item["kind"]=="claim":self.c.now=at(9,33)
            return result
        with patch.object(observer,"atomic_first",side_effect=slow_commit):
            p=self.run_capture()
        self.assertFalse(self.calls)
        r=self.read(p)
        self.assertEqual(r["transportStatus"],"not_requested_due_to_clock")
        self.assertIsNone(r["requestStartedAtJST"])

    def test_process_hard_deadline_and_exact_refusal_code(self):
        import timed_odds_observation as observer
        with patch.object(observer.subprocess,"run",return_value=subprocess.CompletedProcess([],49,b"",b"")) as runner:
            p=self.run_capture(fetch=observer.fetch_existing_netkeiba)
            self.assertEqual(self.read(p)["httpStatus"],429)
            self.assertEqual(runner.call_args.kwargs["timeout"],8)
        self.assertTrue(source_blocked(self.root,DAY))

    def test_transport_timeout_not_replayed(self):
        def timeout(*a):raise subprocess.TimeoutExpired("fixture",8)
        p=self.run_capture(fetch=timeout)
        self.assertEqual(self.read(p)["transportStatus"],"transport_timeout")
        self.assertIsNone(self.run_capture())

    def test_pool_capability_and_one_request_per_call(self):
        a=self.run_capture(pools=("win","place"))
        self.assertEqual(len(self.calls),1)
        b=self.run_capture(pools=("win","place"),fetch=lambda *a:payload(pool="2"))
        self.assertEqual(self.read(b)["claim"]["betType"],"place")
        self.assertNotEqual(a,b)
        self.assertIsNone(self.run_capture(pools=("win","place")))

    def test_tamper_and_path_mismatch_rejected(self):
        p=self.run_capture()
        row=json.loads(p.read_bytes())
        row["quality"]["coverageStatus"]="complete"
        with self.assertRaises(ValueError):
            validate_record(p.relative_to(self.root).as_posix(),json.dumps(row).encode(),DAY)
        with self.assertRaises(ValueError):
            validate_record(p.relative_to(self.root).as_posix().replace("T30","T20"),p.read_bytes(),DAY)

    def test_coverage_distinguishes_missing_and_actual_receipts(self):
        self.run_capture();self.c.now=at(9,45)
        r=coverage_report(self.root,DAY,[RACE],self.c.now)
        self.assertEqual(r["stageCounts"]["T30"]["fresh_timestamp_only"],1)
        self.assertEqual(r["stageCounts"]["T20"]["missing_after_window"],1)
        self.assertFalse(r["formalEligibilityDetermined"])
        changed={**RACE,"start_time":"10:02"}
        self.assertEqual(coverage_report(self.root,DAY,[changed],self.c.now)["stageCounts"]["T30"]["schedule_changed"],1)

    def test_no_obstacle_or_after_post(self):
        self.assertIsNone(choose_due(self.root,DAY,[{**RACE,"surface":"障"}],self.c.now))
        self.assertIsNone(choose_due(self.root,DAY,[RACE],at(10,1)))

    def test_exact_receipts_survive_outbox_failure_and_immutable_conflict(self):
        repo=self.root/"repo";repo.mkdir();remote=self.root/"remote.git";outbox=self.root/"outbox"
        command(repo,"init","-b","main");command(repo,"config","user.name","test")
        command(repo,"config","user.email","test@example.invalid")
        command(repo,"commit","--allow-empty","-m","fixture")
        command(repo,"clone","--bare",str(repo),str(remote));command(repo,"remote","add","origin",str(remote))
        a=collect_due(repo,DAY,[RACE],clock=self.c,fetch=self.fetch,enabled=True)
        self.c.now=at(9,40)
        b=collect_due(repo,DAY,[RACE],clock=self.c,fetch=self.fetch,enabled=True)
        originals={p.relative_to(repo).as_posix():p.read_bytes() for p in repo.glob("reports/**/*.json")}
        self.assertEqual(len(originals),4)
        box=Outbox(repo,outbox,DAY,git=ControlledGit(repo,{"push":1}),today=lambda:"2026-12-20")
        box.capture();self.assertFalse(box.publish());self.assertEqual(len(box.state["pending"]),4)
        resumed=Outbox(repo,outbox,DAY,today=lambda:"2026-12-20")
        self.assertTrue(resumed.publish())
        fresh=self.root/"restart";command(self.root,"clone",str(remote),str(fresh))
        for rel,raw in originals.items():self.assertEqual((fresh/rel).read_bytes(),raw)
        self.assertFalse(resumed.state["pending"])
        rel=a.relative_to(repo).as_posix()
        self.assertEqual(resumed.bytes_for_remote(rel,a.read_bytes(),a.read_bytes()),a.read_bytes())
        with self.assertRaises(PublishError):resumed.bytes_for_remote(rel,b.read_bytes(),a.read_bytes())


if __name__=="__main__":unittest.main()
