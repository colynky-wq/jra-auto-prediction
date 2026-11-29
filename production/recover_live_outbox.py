"""Replay only original, complete formal bundles from trusted live outbox artifacts.

No fetch of prediction inputs, no reconstruction, no root display writes. A
whole four-file bundle is checked against the existing strict audit validator.
"""
from datetime import datetime, timedelta, timezone
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import time

from live_bundle_publisher import Git, PublishError, decode_json

JST = timezone(timedelta(hours=9))
# Keep this recovery outside the already locked earlier cohort.
RECOVERY_START = "2026-11-28"
FAMILIES = ("portfolio_live10", "all_bet_v1/win", "triple_v1/trio", "wide_odds_live10")


def paths_for(date8, rid):
    return [f"reports/{date8}/{family}/{rid}.json" for family in FAMILIES]


def verify_original(root, day, rid, registered):
    from aligned_portfolio_review import validate_bundle
    validate_bundle(root, day, rid, datetime.now(JST), registered)


def recover(root, folder, git=None, validator=verify_original):
    root, folder = Path(root).resolve(), Path(folder).resolve()
    if folder.is_relative_to(root):
        raise PublishError("recovery artifact must be outside checkout")
    git = git or Git(root)
    state = decode_json((folder / "state.json").read_bytes())
    date8 = state["date8"]
    day = datetime.strptime(date8, "%Y%m%d").date().isoformat()
    if day < RECOVERY_START or day > datetime.now(JST).date().isoformat():
        raise PublishError("recovery date outside approved range")
    if state.get("schemaVersion") != 1 or state.get("role", "live") != "live":
        raise PublishError("invalid live outbox manifest")
    observed, pending = state["observed"], state["pending"]
    if not isinstance(observed, dict) or not isinstance(pending, dict):
        raise PublishError("invalid manifest maps")
    prefix = f"reports/{date8}/"
    pattern = re.compile(re.escape(prefix) + r"(?:portfolio_live10|all_bet_v1/win|triple_v1/trio|wide_odds_live10)/(\d{12})\.json")
    candidates = {m.group(1) for p in pending if (m := pattern.fullmatch(p))}
    if not candidates:
        print("NO_PENDING_FORMAL_BUNDLE", date8, "other_pending", len(pending))
        return {"restored": 0, "already": 0, "blocked": 0, "otherPending": len(pending)}

    git.run("fetch", "--no-tags", "origin", "main")
    base = git.run("rev-parse", "FETCH_HEAD").stdout.decode().strip()
    origin = state.get("sourceCommit", "")
    if not re.fullmatch(r"[0-9a-f]{40}", origin) or git.run("merge-base", "--is-ancestor", origin, base, check=False).returncode:
        raise PublishError("original monitor source commit is not in main history")
    def remote(path):
        if not git.run("ls-tree", "-z", base, "--", path).stdout:
            return None
        return git.run("show", f"{base}:{path}").stdout

    protocol = decode_json(remote("production/ALIGNED_PORTFOLIO_PROTOCOL.json"))
    registered = datetime.fromisoformat(protocol["registeredAtJST"])
    writes, restored, already, blocked = {}, 0, 0, 0
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        work = Path(temp)
        for rid in sorted(candidates):
            files = paths_for(date8, rid)
            try:
                payloads = {}
                for path in files:
                    prior = remote(path)
                    if path in pending and pending[path] != observed.get(path):
                        raise PublishError("pending and observed digest disagree")
                    digest = observed.get(path)
                    if digest is not None:
                        if not re.fullmatch(r"[a-f0-9]{64}", digest):
                            raise PublishError("invalid blob digest")
                        source = folder / "blobs" / digest
                        if source.is_symlink():
                            raise PublishError("unsafe blob path")
                        data = source.read_bytes()
                        if hashlib.sha256(data).hexdigest() != digest:
                            raise PublishError("original blob checksum mismatch")
                        if prior is not None and prior != data:
                            raise PublishError("existing frozen record differs")
                    elif prior is not None:
                        data = prior
                    else:
                        raise PublishError("original complete bundle unavailable")
                    payloads[path] = (data, prior)
                    p = work/path
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(data)
                validator(work, day, rid, registered)
                additions = {p: data for p, (data, prior) in payloads.items() if prior is None}
                if additions:
                    writes.update(additions)
                    restored += 1
                else:
                    already += 1
            except (OSError, ValueError, TypeError, KeyError, PublishError) as exc:
                blocked += 1
                print("::warning::FORMAL_RECOVERY_BLOCKED", day, rid, str(exc))
        if writes:
            env = {"GIT_INDEX_FILE": str(work/"git-index")}
            git.run("read-tree", base, env=env)
            for path, data in sorted(writes.items()):
                file = work/"blob"
                file.write_bytes(data)
                oid = git.run("hash-object", "-w", str(file)).stdout.decode().strip()
                git.run("update-index", "--add", "--cacheinfo", f"100644,{oid},{path}", env=env)
            tree = git.run("write-tree", env=env).stdout.decode().strip()
            commit = git.run("commit-tree", tree, "-p", base, "-m",
                             f"Restore original validated T-10 records {date8}").stdout.decode().strip()
            git.run("push", "origin", f"{commit}:refs/heads/main")
    summary = {"restored": restored, "already": already, "blocked": blocked,
               "otherPending": sum(pattern.fullmatch(p) is None for p in pending)}
    print("FORMAL_RECOVERY_SUMMARY", date8, json.dumps(summary), flush=True)
    return summary


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--artifact", required=True)
    args = p.parse_args()
    root = Path(__file__).resolve().parent.parent
    for attempt in range(3):
        try:
            summary = recover(root, args.artifact)
            return 1 if summary["blocked"] else 0
        except (PublishError, OSError, ValueError, KeyError, TypeError) as exc:
            print("::warning::RECOVERY_RETRY", attempt + 1, str(exc))
            if attempt < 2:
                time.sleep(2 ** attempt)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
