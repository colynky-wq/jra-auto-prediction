"""Offline integration tests against a real temporary bare Git repository."""
import json
from pathlib import Path
import tempfile
import unittest

from result_publication_outbox import stage, publish
from test_live_bundle_publisher import command, ControlledGit

DATE8 = "20261129"
DAY = "2026-11-29"
ARCHIVE = f"reports/{DATE8}/ResultData.json"


def result(number, day=DAY, finish=1):
    return {"raceID": f"2026050508{number:02}", "raceDate": day,
            "startTime": f"10:{number:02}", "fieldSize": 2,
            "resultDetailVersion": 2, "resultUpdatedAtJST": "18:00",
            "horses": [{"number": 1, "name": "甲", "finishPosition": finish, "resultStatus": "確定"},
                       {"number": 2, "name": "乙", "finishPosition": 3-finish, "resultStatus": "確定"}]}


class ResultOutboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.remote, self.folder = self.temp/"repo", self.temp/"remote.git", self.temp/"outbox"
        self.root.mkdir()
        command(self.root, "init", "-b", "main")
        command(self.root, "config", "user.name", "test")
        command(self.root, "config", "user.email", "test@example.invalid")
        self.write(self.root, "RaceData.json", [{"frozen": True}])
        self.write(self.root, "ResultData.json", [])
        self.write(self.root, "peer.txt", "original")
        command(self.root, "add", ".")
        command(self.root, "commit", "-m", "initial")
        command(self.root, "clone", "--bare", str(self.root), str(self.remote))
        command(self.root, "remote", "add", "origin", str(self.remote))
        self.head = command(self.root, "rev-parse", "HEAD")
        self.index = (self.root/".git/index").read_bytes()

    def write(self, root, path, data):
        p = root/path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False))

    def remote_read(self, path):
        return json.loads(command(self.remote, "show", "main:" + path))

    def peer(self, path, data):
        peer = self.temp/"peer"
        if not peer.exists():
            command(self.root, "clone", str(self.remote), str(peer))
            command(peer, "config", "user.name", "peer")
            command(peer, "config", "user.email", "peer@example.invalid")
        else:
            command(peer, "pull", "--ff-only")
        self.write(peer, path, data)
        command(peer, "add", ".")
        command(peer, "commit", "-m", "concurrent update")
        command(peer, "push", "origin", "main")

    def test_non_fast_forward_retries_without_losing_receipt_or_peer(self):
        p = stage(self.folder, result(1))
        data = p.read_bytes()
        g = ControlledGit(self.root, before_push=lambda: self.peer("peer.txt", "new"))
        self.assertFalse(publish(self.root, self.folder, DATE8, g))
        self.assertEqual(p.read_bytes(), data)
        self.assertTrue(publish(self.root, self.folder, DATE8))
        self.assertFalse(p.exists())
        self.assertEqual(self.remote_read(ARCHIVE), [result(1)])
        self.assertEqual(self.remote_read("ResultData.json"), [result(1)])
        self.assertEqual(self.remote_read("peer.txt"), "new")
        self.assertEqual(self.remote_read("RaceData.json"), [{"frozen": True}])
        self.assertEqual(command(self.root, "rev-parse", "HEAD"), self.head)
        self.assertEqual((self.root/".git/index").read_bytes(), self.index)

    def test_failed_push_survives_checkout_reset_and_restart(self):
        p = stage(self.folder, result(1))
        self.assertFalse(publish(self.root, self.folder, DATE8, ControlledGit(self.root, {"push": 1})))
        command(self.root, "reset", "--hard", "HEAD")
        command(self.root, "clean", "-fdx")
        self.assertTrue(p.exists())
        self.assertTrue(publish(self.root, self.folder, DATE8))
        self.assertEqual(self.remote_read(ARCHIVE), [result(1)])

    def test_concurrent_result_rows_are_merged(self):
        stage(self.folder, result(1))
        self.peer(ARCHIVE, [result(2)])
        self.assertTrue(publish(self.root, self.folder, DATE8))
        self.assertEqual(self.remote_read(ARCHIVE), [result(1), result(2)])
        self.assertEqual(self.remote_read("ResultData.json"), [result(1), result(2)])

    def test_same_race_conflict_preserved_while_other_result_publishes(self):
        self.peer(ARCHIVE, [result(1)])
        conflict = stage(self.folder, result(1, finish=2))
        good = stage(self.folder, result(2))
        self.assertFalse(publish(self.root, self.folder, DATE8))
        self.assertTrue(conflict.exists())
        self.assertFalse(good.exists())
        self.assertEqual(self.remote_read(ARCHIVE), [result(1), result(2)])

    def test_newer_root_is_preserved(self):
        newer = result(1, day="2026-11-30")
        self.peer("ResultData.json", [newer])
        stage(self.folder, result(1))
        self.assertTrue(publish(self.root, self.folder, DATE8))
        self.assertEqual(self.remote_read(ARCHIVE), [result(1)])
        self.assertEqual(self.remote_read("ResultData.json"), [newer])

    def test_lost_push_reply_is_idempotent(self):
        p = stage(self.folder, result(1))
        self.assertFalse(publish(self.root, self.folder, DATE8, ControlledGit(self.root, lose_reply=True)))
        self.assertTrue(p.exists())
        accepted = command(self.remote, "rev-parse", "main")
        self.assertTrue(publish(self.root, self.folder, DATE8))
        self.assertEqual(command(self.remote, "rev-parse", "main"), accepted)

    def test_corrupt_receipt_is_not_published(self):
        p = stage(self.folder, result(1))
        p.write_text("{}")
        self.assertFalse(publish(self.root, self.folder, DATE8))
        self.assertTrue(p.exists())
        self.assertEqual(self.remote_read("ResultData.json"), [])

    def test_timestamp_only_replay_is_idempotent(self):
        stage(self.folder, result(1))
        self.assertTrue(publish(self.root, self.folder, DATE8))
        accepted = command(self.remote, "rev-parse", "main")
        stage(self.folder, dict(result(1), resultUpdatedAtJST="19:00"))
        self.assertTrue(publish(self.root, self.folder, DATE8))
        self.assertEqual(command(self.remote, "rev-parse", "main"), accepted)


if __name__ == "__main__":
    unittest.main()
