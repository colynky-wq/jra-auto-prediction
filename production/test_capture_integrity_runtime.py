import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture_integrity_runtime as integrity
import live_bundle_publisher as publisher

JST = timezone(timedelta(hours=9))
DATE = "20261219"
NOW = datetime(2026, 12, 19, 9, 0, tzinfo=JST)


def race(rid, surface="芝", name="test", start="10:00"):
    return {"race_id": rid, "race_no": int(rid[-2:]), "venue": "阪神",
            "start_time": start, "surface": surface, "race_name": name}


class IntegrityJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.races = [race("202609050501"), race("202609050504", "障", "障害OP"),
                      race("202609050506", "")]

    def test_schedule_includes_obstacles_and_warns_about_gaps(self):
        path = integrity.record_schedule(self.root, DATE, self.races, NOW)
        item = json.loads(path.read_text())
        self.assertEqual(item["rosterCount"], 3)
        self.assertEqual({r["raceID"]: r["scope"] for r in item["races"]},
                         {"202609050501": "eligible_flat",
                          "202609050504": "excluded_obstacle",
                          "202609050506": "course_unverified"})
        self.assertEqual(item["possibleNumberGaps"]["阪神"], [2, 3, 5])
        self.assertFalse(item["eligibleForFormalValidation"])

    def test_observations_are_immutable_idempotent_and_independent(self):
        first = integrity.record_schedule(self.root, DATE, self.races, NOW)
        original = first.read_bytes()
        self.assertEqual(first, integrity.record_schedule(self.root, DATE, self.races, NOW))
        second = integrity.record_schedule(self.root, DATE, self.races[:-1], NOW + timedelta(minutes=2))
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(len(list(first.parent.glob("*.json"))), 2)

    def test_source_freshness_rejection_retains_receipt_not_forecast(self):
        path = integrity.record_source_observation(
            self.root, DATE, self.races[0], NOW, NOW + timedelta(seconds=1),
            "netkeiba_api", "2026-12-19 08:00:00", 16, "win_odds_source_stale_over_30m")
        item = json.loads(path.read_text())
        self.assertEqual(item["status"], "win_odds_source_stale_over_30m")
        self.assertTrue(item["receivedBeforeScheduledPost"])
        self.assertFalse(item["eligibleForFormalValidation"])
        self.assertNotIn("odds", item)
        self.assertNotIn("prediction", item)

    def test_late_receipt_not_marked_prerace(self):
        path = integrity.record_source_observation(
            self.root, DATE, self.races[0], NOW, NOW + timedelta(hours=2),
            "netkeiba_api", None, None, "transport_error")
        self.assertFalse(json.loads(path.read_text())["receivedBeforeScheduledPost"])

    def test_wrong_date_and_reverse_timestamps_rejected(self):
        with self.assertRaises(ValueError):
            integrity.record_schedule(self.root, DATE, self.races, NOW + timedelta(days=1))
        with self.assertRaises(ValueError):
            integrity.record_source_observation(self.root, DATE, self.races[0],
                NOW, NOW - timedelta(seconds=1), "netkeiba_api", None, None, "error")

    def test_refusal_persists_across_new_worker_without_blocking_next_day(self):
        self.assertFalse(integrity.jra_refusal_recorded(self.root, DATE))
        integrity.record_jra_refusal(self.root, DATE, self.races[0]["race_id"],
                                    [r["race_id"] for r in self.races], NOW, "HTTP 403")
        self.assertTrue(integrity.jra_refusal_recorded(self.root, DATE))
        self.assertFalse(integrity.jra_refusal_recorded(self.root, "20261220"))
        blocked = integrity.record_blocked_session(
            self.root, DATE, [self.races[0]["race_id"]], NOW + timedelta(minutes=5))
        self.assertFalse(json.loads(blocked.read_text())["eligibleForFormalValidation"])

    def test_legacy_refusal_marker_is_respected_without_parsing(self):
        path = self.root / "reports" / DATE / "JRAWinOddsFallbackAccessRestricted.json"
        path.parent.mkdir(parents=True)
        path.write_text("damaged")
        self.assertTrue(integrity.jra_refusal_recorded(self.root, DATE))

    def test_legacy_optional_odds_refusal_does_not_block_authorized_primary(self):
        path = self.root / "reports" / DATE / "JRAWinOddsFallbackAccessRestricted.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"reason": "jra_odds_access_restricted_http_403"}))
        self.assertFalse(integrity.jra_refusal_recorded(self.root, DATE))
        path.write_text(json.dumps({"reason": "jra_navigation_access_restricted_http_403"}))
        self.assertTrue(integrity.jra_refusal_recorded(self.root, DATE))

    def test_publisher_validates_fingerprint_and_flags(self):
        path = integrity.record_schedule(self.root, DATE, self.races, NOW)
        local = path.read_bytes()
        journal = path.relative_to(self.root).as_posix()
        box = publisher.Outbox.__new__(publisher.Outbox)
        box.date8 = DATE
        self.assertEqual(box.bytes_for_remote(journal, local, None), local)
        self.assertEqual(box.bytes_for_remote(journal, local, local), local)
        item = json.loads(local)
        item["eligibleForFormalValidation"] = True
        with self.assertRaises(publisher.PublishError):
            box.bytes_for_remote(journal, json.dumps(item).encode(), None)
        with self.assertRaises(publisher.PublishError):
            box.bytes_for_remote(journal.replace(path.name, "wrong.json"), local, None)

    def test_real_git_outbox_freezes_journal(self):
        repo, outbox_dir = self.root / "repo", self.root / "outbox"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "commit", "--allow-empty", "-qm", "fixture"], cwd=repo, check=True)
        path = integrity.record_schedule(repo, DATE, self.races, NOW)
        box = publisher.Outbox(repo, outbox_dir, DATE, today=lambda: "2026-12-19")
        box.capture()
        rel = path.relative_to(repo).as_posix()
        digest = box.state["pending"][rel]
        self.assertEqual((outbox_dir/"blobs"/digest).read_bytes(), path.read_bytes())
        resumed = publisher.Outbox(repo, outbox_dir, DATE, today=lambda: "2026-12-19")
        self.assertEqual(resumed.state["pending"][rel], digest)

    def test_integrity_journal_survives_failed_publish_and_remote_restarts(self):
        from test_live_bundle_publisher import command, ControlledGit
        repo, remote, outbox_dir = self.root / "repo", self.root / "remote.git", self.root / "outbox"
        repo.mkdir()
        command(repo, "init", "-b", "main")
        command(repo, "config", "user.name", "test")
        command(repo, "config", "user.email", "test@example.invalid")
        command(repo, "commit", "--allow-empty", "-m", "fixture")
        command(repo, "clone", "--bare", str(repo), str(remote))
        command(repo, "remote", "add", "origin", str(remote))
        path = integrity.record_jra_refusal(repo, DATE, self.races[0]["race_id"],
            [r["race_id"] for r in self.races], NOW, "HTTP 403")
        rel = path.relative_to(repo).as_posix()
        original = path.read_bytes()
        box = publisher.Outbox(repo, outbox_dir, DATE, git=ControlledGit(repo, {"push": 1}),
                               today=lambda: "2026-12-19")
        box.capture()
        self.assertFalse(box.publish())
        self.assertIn(rel, box.state["pending"])
        # A separate outbox instance reuses the frozen original bytes, not a
        # new source response or prediction.
        resumed = publisher.Outbox(repo, outbox_dir, DATE, today=lambda: "2026-12-19")
        self.assertTrue(resumed.publish())
        self.assertEqual(command(remote, "show", "main:" + rel), original.decode().strip())
        fresh_checkout = self.root / "restart"
        command(self.root, "clone", str(remote), str(fresh_checkout))
        self.assertTrue(integrity.jra_refusal_recorded(fresh_checkout, DATE))
        self.assertEqual((fresh_checkout / rel).read_bytes(), original)



class FreezeOrderTests(unittest.TestCase):
    class FakeMonitor:
        def poll(self): return 0
        def wait(self, **kwargs): return 0

    class FakeOutbox:
        def __init__(self, actions):
            self.actions = actions
            self.state = {"pending": {}}
            self.errors = []
        def capture(self): self.actions.append("freeze")
        def publish(self):
            self.actions.append("publish")
            return True

    def test_freezes_before_and_after_optional_builders(self):
        actions = []
        box = self.FakeOutbox(actions)
        def run(*args, **kwargs):
            actions.append("builder")
            return subprocess.CompletedProcess(args, 0)
        with patch.object(publisher.subprocess, "Popen", return_value=self.FakeMonitor()), \
             patch.object(publisher.subprocess, "run", side_effect=run):
            self.assertEqual(publisher.run_session(".", box, ["fixture"], builders=["builder.py"]), 0)
        self.assertEqual(actions, ["freeze", "builder", "freeze", "publish"])

    def test_unexpected_builder_failure_still_freezes(self):
        actions = []
        box = self.FakeOutbox(actions)
        with patch.object(publisher.subprocess, "Popen", return_value=self.FakeMonitor()), \
             patch.object(publisher.subprocess, "run", side_effect=RuntimeError("fixture")):
            with self.assertRaises(RuntimeError):
                publisher.run_session(".", box, ["fixture"], builders=["builder.py"])
        self.assertEqual(actions, ["freeze", "freeze"])

    def test_interrupt_still_freezes(self):
        actions = []
        box = self.FakeOutbox(actions)
        with patch.object(publisher.subprocess, "Popen", return_value=self.FakeMonitor()), \
             patch.object(publisher.subprocess, "run", side_effect=KeyboardInterrupt()):
            self.assertEqual(publisher.run_session(".", box, ["fixture"], builders=["builder.py"]), 130)
        self.assertEqual(actions, ["freeze", "freeze"])

class MonitorIntegrationTests(unittest.TestCase):
    """Import the actual modules with external dependencies replaced by stubs."""
    def _module(self, name, **attrs):
        from types import ModuleType
        module = ModuleType(name)
        vars(module).update(attrs)
        return module

    def _load(self, name, filename, stubs):
        from importlib.util import spec_from_file_location, module_from_spec
        spec = spec_from_file_location(name, Path(__file__).resolve().parent / filename)
        module = module_from_spec(spec)
        with patch.dict(sys.modules, stubs):
            spec.loader.exec_module(module)
        return module

    def test_rejected_primary_observation_is_saved_without_data_promotion(self):
        from win_odds_freshness import WinOddsFreshnessError
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            class EntryDenied(Exception): pass
            class EntryUnavailable(Exception): pass
            class OddsDenied(Exception): pass
            base = self._module("live_monitor_dry_run", MODE="live", TARGET_DATE8=DATE,
                                now_jst=lambda: NOW)
            stubs = {
                "lightgbm": self._module("lightgbm"), "numpy": self._module("numpy"),
                "pandas": self._module("pandas"), "requests": self._module("requests"),
                "horse_identity_runtime": self._module("horse_identity_runtime", assign_horse_keys=lambda *a: None),
                "jra_entry_source": self._module("jra_entry_source", JRAEntryAccessRestricted=EntryDenied,
                                                  JRAEntryUnavailable=EntryUnavailable),
                "jra_win_odds_source": self._module("jra_win_odds_source", JRAAccessRestricted=OddsDenied,
                                                    fetch_jra_win_odds=lambda *a: None),
                "live_monitor_dry_run": base,
                "topk_runtime": self._module("topk_runtime", predict_top2_top3=lambda *a: None),
            }
            monitor = self._load("test_live_monitor_topk", "live_monitor_topk.py", stubs)
            monitor.HERE = root / "production"
            with patch.dict(os.environ, {"KEIBAAI_CAPTURE_PRERACE": "1"}):
                with self.assertRaises(WinOddsFreshnessError):
                    monitor._read_fresh_win_odds(
                        lambda: ([1, 2], {"data": {"official_datetime": "2026-12-19 08:00:00"}}),
                        race=race("202609050501"), provider="netkeiba_api")
            journals = list((root / "reports" / DATE / "capture_integrity_v1" / "source_observation").glob("*.json"))
            self.assertEqual(len(journals), 1)
            saved = json.loads(journals[0].read_text())
            self.assertEqual(saved["status"], "win_odds_source_stale_over_30m")
            self.assertFalse(saved["eligibleForFormalValidation"])

    def test_prior_refusal_blocks_worker_before_history_or_prediction(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            class EntryDenied(Exception): pass
            class OddsDenied(Exception): pass
            class PostChanged(Exception): pass
            rid = "202609050501"
            integrity.record_jra_refusal(root, DATE, rid, [rid], NOW, "HTTP 403")
            base = self._module("live_monitor_dry_run",
                MODE="live", TARGET_DATE8=DATE, TARGET_RACE_ID="",
                WINDOW_EARLY_MINUTES=12, WINDOW_LATE_MINUTES=8,
                HERE=root / "production", SESSION=Mock(),
                now_jst=lambda: NOW, fetch_schedule=lambda date: [race(rid)],
                print_schedule=lambda rows: None, fail=Mock(), load_history=Mock())
            topk = self._module("live_monitor_topk", predict_live_race_topk=Mock())
            stubs = {
                "pandas": self._module("pandas"),
                "requests.adapters": self._module("requests.adapters", HTTPAdapter=Mock()),
                "urllib3.util.retry": self._module("urllib3.util.retry", Retry=Mock()),
                "live_monitor_dry_run": base, "live_monitor_topk": topk,
                "live_monitor_topk_publish": self._module("live_monitor_topk_publish", main=lambda: None),
                "jra_win_odds_source": self._module("jra_win_odds_source", JRAAccessRestricted=OddsDenied),
                "jra_entry_source": self._module("jra_entry_source", JRAEntryAccessRestricted=EntryDenied),
                "official_capture_clock": self._module("official_capture_clock", OfficialPostChanged=PostChanged),
                "pace_recording_events": self._module("pace_recording_events", save_schedule=lambda *a: None),
            }
            with patch.dict(os.environ, {"KEIBAAI_CAPTURE_PRERACE": "1", "KEIBAAI_LIVE_GRACE_MINUTES": "5"}):
                worker = self._load("test_resilient_entrypoint", "resilient_live_entrypoint.py", stubs)
                with patch.dict(sys.modules, stubs):
                    with self.assertRaisesRegex(SystemExit, "PRIOR_SAME_DAY"):
                        worker.resilient_main()
            base.load_history.assert_not_called()
            topk.predict_live_race_topk.assert_not_called()
            blocked = list((root/"reports"/DATE/"capture_integrity_v1"/"provider_blocked_session").glob("*.json"))
            self.assertEqual(len(blocked), 1)



if __name__ == "__main__":
    unittest.main()
