import unittest
from pathlib import Path
import re
import subprocess
from datetime import datetime, timezone

from research_capture_guard import JST, allowed


class GuardTests(unittest.TestCase):
    def test_boundaries(self):
        for hour, minute, expected in [(7, 29, True), (7, 30, False),
                                       (12, 0, False), (17, 34, False),
                                       (17, 35, True), (23, 59, True)]:
            with self.subTest(hour=hour, minute=minute):
                self.assertEqual(allowed(datetime(2026, 11, 29, hour, minute, tzinfo=JST)), expected)

    def test_utc_conversion(self):
        self.assertFalse(allowed(datetime(2026, 11, 28, 23, 0, tzinfo=timezone.utc)))
        self.assertTrue(allowed(datetime(2026, 11, 29, 8, 35, tzinfo=timezone.utc)))

    def test_no_weekday_assumption(self):
        self.assertFalse(allowed(datetime(2026, 12, 1, 12, tzinfo=JST)))

    def test_naive_time_rejected(self):
        with self.assertRaises(ValueError):
            allowed(datetime(2026, 11, 29, 12))


class WorkflowGuardTests(unittest.TestCase):
    def read(self, name):
        return (Path(__file__).resolve().parent.parent / ".github/workflows" / name).read_text()

    def test_result_collection_and_strict_audit_remain_independent(self):
        s = self.read("keibaai-live-result-sync.yml")
        receipt = s.index("python -u production/build_result_data_live.py")
        guard = s.index("Optional result research deferred")
        audit = s.index("if ! bash production/publish_aligned_audit_from_main.sh")
        self.assertLess(receipt, guard)
        self.assertLess(guard, audit)
        self.assertIn("40 8 * * *", s)
        self.assertIn("Derived publication deferred", s)

    def test_all_portfolio_triggers_and_retry_are_guarded(self):
        s = self.read("keibaai-portfolio-research.yml")
        self.assertNotIn("25 23 * * 0,5,6", s)
        self.assertIn("Reserve live acquisition hours for every trigger", s)
        self.assertEqual(s.count("production/research_capture_guard.py"), 3)
        self.assertLess(s.index("Research publication deferred"), s.index("if git push origin HEAD:main"))

    def test_workflow_shell_syntax(self):
        for name in ("keibaai-live-result-sync.yml", "keibaai-portfolio-research.yml"):
            lines = self.read(name).splitlines()
            for i, line in enumerate(lines):
                if not re.fullmatch(r"\s+run: \|", line):
                    continue
                indent = len(line) - len(line.lstrip())
                body = []
                for row in lines[i+1:]:
                    if row.strip() and len(row) - len(row.lstrip()) <= indent:
                        break
                    body.append(row[indent+2:] if row.strip() else "")
                script = re.sub(r"\$\{\{.*?\}\}", "placeholder", "\n".join(body))
                p = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
                self.assertEqual(p.returncode, 0, f"{name}:{i+1}: {p.stderr}")


if __name__ == "__main__":
    unittest.main()
