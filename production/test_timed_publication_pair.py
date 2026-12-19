"""Offline local Git regression tests; never call or write a real provider."""
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from live_bundle_publisher import Outbox
from test_live_bundle_publisher import command, ControlledGit
from timed_odds_observation import JST, make_claim, make_receipt, canonical, relpath, validate_record

DATE8="20261220"; DAY="2026-12-20"
NOW=datetime(2026,12,20,9,30,tzinfo=JST)
RACE={"race_id":"202609050501","start_time":"10:00","surface":"芝","race_name":"fixture"}
OTHER={**RACE,"race_id":"202609050502"}


def pair(race=RACE, stamp=NOW):
    claim=make_claim(DATE8,race,"T30","win",stamp)
    raw=b'{"status":"middle","data":{"official_datetime":"2026-12-20 09:25:00","odds":{"1":{"01":["2.5"]}}}}'
    receipt=make_receipt(claim,stamp,stamp,raw,"received")
    return {relpath(DATE8,race["race_id"],"T30","win","claim"):canonical(claim)+b"\n",
            relpath(DATE8,race["race_id"],"T30","win","receipt"):canonical(receipt)+b"\n"}


class TestTimedPublicationPairs(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.root=self.base/"work";self.root.mkdir()
        self.remote=self.base/"remote.git"
        self.out=self.base/"outbox"
        command(self.root,"init","-b","main")
        command(self.root,"config","user.name","test")
        command(self.root,"config","user.email","test@example.invalid")
        command(self.root,"commit","--allow-empty","-m","fixture")
        command(self.root,"clone","--bare",str(self.root),str(self.remote))
        command(self.root,"remote","add","origin",str(self.remote))
        self.initial=command(self.root,"rev-parse","HEAD")
        self.records=pair()
        self.claim,self.receipt=list(self.records)

    def write(self,files):
        for path,raw in files.items():
            dest=self.root/path;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(raw)

    def peer(self,files):
        peer=self.base/"peer"
        if not peer.exists():
            command(self.root,"clone",str(self.remote),str(peer))
            command(peer,"config","user.name","peer")
            command(peer,"config","user.email","peer@example.invalid")
        else:
            command(peer,"pull","--ff-only")
        for path,raw in files.items():
            dest=peer/path;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(raw)
        command(peer,"add",".");command(peer,"commit","-m","peer update")
        command(peer,"push","origin","main")

    def publisher(self,git=None):
        return Outbox(self.root,self.out,DATE8,git=git,today=lambda:DAY)

    def remote_raw(self,path):
        import subprocess
        check=subprocess.run(["git","show","main:"+path],cwd=self.remote,capture_output=True)
        return check.stdout if check.returncode==0 else None

    def check_pair(self,expected):
        for path,raw in expected.items():
            self.assertEqual(self.remote_raw(path),raw)
        c,r=[validate_record(p,raw,DATE8) for p,raw in expected.items()]
        self.assertEqual(c,r["claim"])

    def test_conflicting_remote_claim_holds_both_and_other_group_publishes(self):
        rival=pair(stamp=NOW+timedelta(seconds=1))
        self.peer({self.claim:rival[self.claim]})
        other=pair(OTHER)
        self.write({**self.records,**other,"reports/"+DATE8+"/unrelated.json":b'{"fixture":true}'})
        box=self.publisher();box.capture()
        frozen={p:box.state["pending"][p] for p in self.records}
        self.assertFalse(box.publish())
        self.assertEqual(self.remote_raw(self.claim),rival[self.claim])
        self.assertIsNone(self.remote_raw(self.receipt))
        self.assertEqual(box.state["pending"],frozen)
        self.check_pair(other)
        self.assertEqual(self.remote_raw("reports/"+DATE8+"/unrelated.json"),b'{"fixture":true}')
        for p,d in frozen.items():
            self.assertEqual((self.out/"blobs"/d).read_bytes(),self.records[p])

    def test_claim_first_then_receipt_with_restart(self):
        self.write({self.claim:self.records[self.claim]})
        box=self.publisher();box.capture();self.assertTrue(box.publish())
        self.assertEqual(self.remote_raw(self.claim),self.records[self.claim])
        self.assertIsNone(self.remote_raw(self.receipt))
        self.write({self.receipt:self.records[self.receipt]})
        box=self.publisher();box.capture();self.assertTrue(box.publish())
        self.check_pair(self.records)
        self.assertFalse(box.state["pending"])

    def test_orphan_local_receipt_held(self):
        self.write({self.receipt:self.records[self.receipt]})
        box=self.publisher();box.capture();self.assertFalse(box.publish())
        self.assertIsNone(self.remote_raw(self.receipt))
        self.assertEqual(set(box.state["pending"]),{self.receipt})

    def test_valid_but_mismatched_local_pair_held(self):
        other=pair(stamp=NOW+timedelta(seconds=1))
        self.write({self.claim:self.records[self.claim],self.receipt:other[self.receipt]})
        box=self.publisher();box.capture();self.assertFalse(box.publish())
        self.assertIsNone(self.remote_raw(self.claim))
        self.assertIsNone(self.remote_raw(self.receipt))
        self.assertEqual(set(box.state["pending"]),set(self.records))

    def test_existing_remote_orphan_never_silently_repaired(self):
        self.peer({self.receipt:self.records[self.receipt]})
        self.write(self.records)
        box=self.publisher();box.capture();self.assertFalse(box.publish())
        self.assertIsNone(self.remote_raw(self.claim))
        self.assertEqual(self.remote_raw(self.receipt),self.records[self.receipt])
        self.assertEqual(set(box.state["pending"]),set(self.records))

    def test_corrupt_blob_holds_entire_group(self):
        self.write(self.records)
        box=self.publisher();box.capture()
        digest=box.state["pending"][self.receipt]
        (self.out/"blobs"/digest).write_bytes(b"corrupted")
        self.assertFalse(box.publish())
        self.assertIsNone(self.remote_raw(self.claim))
        self.assertIsNone(self.remote_raw(self.receipt))
        self.assertEqual(set(box.state["pending"]),set(self.records))

    def test_lost_response_then_restart_no_duplicate_commit(self):
        self.write(self.records)
        box=self.publisher(ControlledGit(self.root,lose_reply=True))
        box.capture();self.assertFalse(box.publish())
        accepted=command(self.remote,"rev-parse","main")
        box=self.publisher();self.assertTrue(box.publish())
        self.assertEqual(command(self.remote,"rev-parse","main"),accepted)
        self.check_pair(self.records)

    def test_capture_cannot_replace_frozen_pair_even_after_push_failure(self):
        self.write(self.records)
        box=self.publisher(ControlledGit(self.root,{"push":1}))
        box.capture();self.assertFalse(box.publish())
        old=dict(box.state["pending"])
        changed=pair(stamp=NOW+timedelta(seconds=2))
        self.write(changed)
        box=self.publisher();box.capture()
        self.assertEqual(box.state["pending"],old)
        self.assertEqual(set(box.errors),set(self.records))
        self.assertTrue(box.publish())
        self.check_pair(self.records)
        for p,d in old.items():
            self.assertEqual((self.out/"blobs"/d).read_bytes(),self.records[p])
        self.assertEqual(command(self.root,"rev-parse","HEAD"),self.initial)

    def test_race_during_push_then_retry_rechecks_pinned_remote_pair(self):
        rival=pair(stamp=NOW+timedelta(seconds=1))
        self.write(self.records)
        box=self.publisher(ControlledGit(self.root,before_push=lambda:self.peer({self.claim:rival[self.claim]})))
        box.capture();self.assertFalse(box.publish())
        box=self.publisher();self.assertFalse(box.publish())
        self.assertEqual(self.remote_raw(self.claim),rival[self.claim])
        self.assertIsNone(self.remote_raw(self.receipt))
        self.assertEqual(set(box.state["pending"]),set(self.records))

    def test_paired_bytes_staged_from_same_verified_snapshot(self):
        self.write(self.records)
        box=self.publisher();box.capture()
        original=box.timed_pair_preflight
        def after_preflight(base):
            result=original(base)
            # Even if the receipt blob becomes unavailable immediately
            # after group validation, staging uses the checked bytes.
            (self.out/"blobs"/box.state["pending"][self.receipt]).unlink()
            return result
        box.timed_pair_preflight=after_preflight
        self.assertTrue(box.publish())
        self.check_pair(self.records)

if __name__=="__main__":
    unittest.main()
