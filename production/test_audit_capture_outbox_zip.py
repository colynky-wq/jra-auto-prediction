import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from audit_capture_outbox_zip import audit_archives
from recover_live_outbox import FAMILIES

DATE = "20261219"
RID = "202609050501"


class ZipAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)

    def fixture(self, name, files, pending=(), corrupt=None, extra=None, date=DATE):
        path = self.root / name
        hashes = {p: hashlib.sha256(b).hexdigest() for p, b in files.items()}
        state = {
            "schemaVersion": 1, "role": "live", "date8": date,
            "sourceCommit": "a" * 40, "observed": hashes,
            "pending": {p: hashes[p] for p in pending},
        }
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("state.json", json.dumps(state))
            for digest in set(hashes.values()):
                p = next(p for p in files if hashes[p] == digest)
                z.writestr("blobs/" + digest, b"bad" if p == corrupt else files[p])
            if extra:
                z.writestr(extra, "unsafe")
        return path

    def test_dedupe_paths_and_never_merge_formal_bundles_between_archives(self):
        files = {f"reports/{DATE}/{family}/{RID}.json": b"{}" for family in FAMILIES}
        first, second = list(files)[:2], list(files)[2:]
        a = self.fixture("a.zip", {p: files[p] for p in first}, first)
        b = self.fixture("b.zip", {p: files[p] for p in second}, second)
        result = audit_archives([a, b], DATE)
        self.assertEqual(result["verifiedUniquePaths"], 4)
        self.assertEqual(result["pendingFilesTotalAcrossArchives"], 4)
        self.assertEqual(result["completePendingFileSetsForStrictReview"], [])
        self.assertFalse(result["formalEligibilityDetermined"])
        self.assertFalse(result["publicationAttempted"])

    def test_complete_pending_bundle_is_only_a_candidate_for_strict_review(self):
        files = {f"reports/{DATE}/{family}/{RID}.json": b"{}" for family in FAMILIES}
        archive = self.fixture("full.zip", files, list(files))
        result = audit_archives([archive], DATE)
        self.assertEqual(result["completePendingFileSetsForStrictReview"], [RID])
        self.assertFalse(result["formalEligibilityDetermined"])

    def test_corrupt_blob_and_unsafe_member_are_rejected(self):
        path = f"reports/{DATE}/test.json"
        a = self.fixture("corrupt.zip", {path: b"{}"}, [path], corrupt=path)
        b = self.fixture("unsafe.zip", {path: b"{}"}, [path], extra="../escape")
        result = audit_archives([a, b], DATE)
        self.assertEqual(result["badBlobCountTotal"], 1)
        self.assertEqual(result["verifiedUniquePaths"], 0)
        self.assertEqual(len(result["failedArchives"]), 1)
        self.assertFalse((self.root.parent/"escape").exists())

    def test_other_day_is_not_mixed_and_manifest_paths_are_checked(self):
        a = self.fixture("other.zip", {"reports/20261220/test.json": b"{}"}, date="20261220")
        b = self.fixture("wrong-path.zip", {"production/secret.py": b"{}"})
        result = audit_archives([a, b], DATE)
        self.assertEqual(len(result["failedArchives"]), 2)
        self.assertEqual(result["verifiedUniquePaths"], 0)

    def test_mutable_path_versions_are_distinguished(self):
        path = f"reports/{DATE}/status.json"
        a = self.fixture("a.zip", {path: b'{"a":1}'})
        b = self.fixture("b.zip", {path: b'{"a":2}'})
        result = audit_archives([a, b], DATE)
        self.assertEqual(result["verifiedUniquePaths"], 1)
        self.assertEqual(result["pathsWithDifferentVerifiedVersions"], 1)


if __name__ == "__main__":
    unittest.main()
