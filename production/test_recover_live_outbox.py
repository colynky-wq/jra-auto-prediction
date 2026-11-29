"""Offline real-Git replay tests: no network or newly generated predictions."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from recover_live_outbox import paths_for, recover
from test_live_bundle_publisher import command, ControlledGit
from live_bundle_publisher import PublishError

DATE = "20261129"
RID = "202605050801"


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.remote, self.folder = self.temp/"repo", self.temp/"remote.git", self.temp/"original"
        self.root.mkdir()
        command(self.root, "init", "-b", "main")
        command(self.root, "config", "user.name", "test")
        command(self.root, "config", "user.email", "test@example.invalid")
        (self.root/"production").mkdir()
        (self.root/"production/ALIGNED_PORTFOLIO_PROTOCOL.json").write_text(
            '{"registeredAtJST":"2026-11-02T23:45:45+09:00"}')
        (self.root/"RaceData.json").write_text('[{"newer":true}]')
        command(self.root, "add", ".")
        command(self.root, "commit", "-m", "initial")
        command(self.root, "clone", "--bare", str(self.root), str(self.remote))
        command(self.root, "remote", "add", "origin", str(self.remote))
        self.head = command(self.root, "rev-parse", "HEAD")
        self.files = paths_for(DATE, RID)
        self.data = {p: ('{"original":' + str(i) + '}\n').encode()
                     for i, p in enumerate(self.files)}
        (self.folder/"blobs").mkdir(parents=True)
        self.manifest()

    def manifest(self, omit=None, pending=None):
        observed = {}
        for path, data in self.data.items():
            if path == omit:
                continue
            digest = hashlib.sha256(data).hexdigest()
            (self.folder/"blobs"/digest).write_bytes(data)
            observed[path] = digest
        (self.folder/"state.json").write_text(json.dumps({
            "schemaVersion": 1, "date8": DATE, "role": "live", "sourceCommit": self.head,
            "observed": observed, "pending": observed if pending is None else pending,
        }))

    def validator(self, root, day, rid, registered):
        self.assertEqual(day, "2026-11-29")
        self.assertEqual(rid, RID)
        for p, data in self.data.items():
            self.assertEqual((root/p).read_bytes(), data)

    def test_exact_original_bytes_and_idempotency(self):
        original = (self.folder/"state.json").read_bytes()
        r = recover(self.root, self.folder, validator=self.validator)
        self.assertEqual(r["restored"], 1)
        for path, data in self.data.items():
            self.assertEqual(command(self.remote, "show", "main:" + path), data.decode().strip())
        self.assertEqual(command(self.remote, "show", "main:RaceData.json"), '[{"newer":true}]')
        self.assertEqual((self.folder/"state.json").read_bytes(), original)
        commit = command(self.remote, "rev-parse", "main")
        self.assertEqual(recover(self.root, self.folder, validator=self.validator)["already"], 1)
        self.assertEqual(command(self.remote, "rev-parse", "main"), commit)

    def test_incomplete_bundle_not_published(self):
        self.manifest(omit=self.files[-1])
        r = recover(self.root, self.folder, validator=self.validator)
        self.assertEqual(r["blocked"], 1)
        self.assertEqual(command(self.remote, "rev-parse", "main"), self.head)

    def test_invalid_full_validation_blocks_all_four(self):
        def invalid(*args):
            raise ValueError("outside original capture window")
        r = recover(self.root, self.folder, validator=invalid)
        self.assertEqual(r["blocked"], 1)
        self.assertEqual(command(self.remote, "rev-parse", "main"), self.head)

    def test_corrupt_blob_and_push_failure_never_change_remote(self):
        with self.assertRaises(PublishError):
            recover(self.root, self.folder, git=ControlledGit(self.root, {"push": 1}),
                    validator=self.validator)
        self.assertEqual(command(self.remote, "rev-parse", "main"), self.head)
        digest = hashlib.sha256(self.data[self.files[0]]).hexdigest()
        (self.folder/"blobs"/digest).write_bytes(b"bad")
        r = recover(self.root, self.folder, validator=self.validator)
        self.assertEqual(r["blocked"], 1)
        self.assertEqual(command(self.remote, "rev-parse", "main"), self.head)

    def test_existing_different_frozen_bytes_not_overwritten(self):
        p = self.root/self.files[0]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('{"existing":true}')
        command(self.root, "add", ".")
        command(self.root, "commit", "-m", "other original")
        command(self.root, "push", "origin", "main")
        r = recover(self.root, self.folder, validator=self.validator)
        self.assertEqual(r["blocked"], 1)
        self.assertEqual(command(self.remote, "show", "main:"+self.files[0]), '{"existing":true}')


if __name__ == "__main__":
    unittest.main()
