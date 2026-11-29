"""Durable, date-scoped result publication without checkout/reset/rebase.

Only completed result rows are staged. Frozen pre-race inputs and audit
projections are outside this publisher's write scope.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from live_bundle_publisher import Git, PublishError, atomic, decode_json


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def validate(row, day):
    if (not isinstance(row, dict) or row.get("raceDate") != day
            or not re.fullmatch(r"\d{12}", str(row.get("raceID") or ""))):
        raise PublishError("result row identity mismatch")
    horses = row.get("horses")
    if not isinstance(horses, list) or not horses:
        raise PublishError("empty result field")
    numbers = [h.get("number") for h in horses]
    if any(type(n) is not int or not 1 <= n <= 18 for n in numbers) or len(numbers) != len(set(numbers)):
        raise PublishError("invalid result horse numbers")
    if row.get("fieldSize") != len(horses):
        raise PublishError("result field size mismatch")
    if not any(h.get("finishPosition") == 1 for h in horses):
        raise PublishError("result winner unavailable")
    terminal = {"取消", "出走取消", "除外", "競走除外", "中止", "競走中止", "失格"}
    for h in horses:
        f = h.get("finishPosition")
        if f is None:
            if str(h.get("resultStatus") or "").replace(" ", "").replace("　", "") not in terminal:
                raise PublishError("result not final")
        elif type(f) is not int or not 1 <= f <= len(horses):
            raise PublishError("invalid finish")
    return row


def comparable(row):
    # The receipt time is not a change to a confirmed result.
    return {k: v for k, v in row.items() if k != "resultUpdatedAtJST"}


def core(row):
    return sorted((h["number"], h.get("name"), h.get("finishPosition"),
                   h.get("resultStatus")) for h in row["horses"])


def merge_row(prior, incoming):
    if prior is None:
        return incoming
    if comparable(prior) == comparable(incoming):
        return prior
    # A validated detail upgrade may enrich an existing receipt only if
    # race identity, entrants and official outcomes still agree.
    if (int(prior.get("resultDetailVersion") or 0) < int(incoming.get("resultDetailVersion") or 0)
            and core(prior) == core(incoming)):
        return incoming
    if (int(prior.get("resultDetailVersion") or 0) > int(incoming.get("resultDetailVersion") or 0)
            and core(prior) == core(incoming)):
        return prior
    raise PublishError("conflicting confirmed result; retained for review: " + incoming["raceID"])


def stage(folder, row):
    day = row.get("raceDate")
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise PublishError("invalid receipt date")
    validate(row, day)
    data = encoded(row)
    digest = hashlib.sha256(data).hexdigest()
    path = Path(folder) / day.replace("-", "") / (digest + ".json")
    if not path.exists():
        atomic(path, data)
    return path


def read_remote(git, base, path):
    if not git.run("ls-tree", "-z", base, "--", path).stdout:
        return None
    return git.run("show", f"{base}:{path}").stdout


def index_rows(raw, day):
    rows = {}
    if raw is None:
        return rows
    payload = decode_json(raw)
    if not isinstance(payload, list):
        raise PublishError("result archive is not an array")
    for row in payload:
        validate(row, day)
        rid = row["raceID"]
        if rid in rows:
            raise PublishError("duplicate published result race")
        rows[rid] = row
    return rows


def ordered(rows):
    return sorted(rows.values(), key=lambda r: (r.get("startTime") or "", r["raceID"]))


def publish(root, folder, date8, git=None):
    root, folder = Path(root).resolve(), Path(folder).resolve()
    if folder.is_relative_to(root):
        raise PublishError("outbox must be outside checkout")
    day = datetime.strptime(date8, "%Y%m%d").date().isoformat()
    git = git or Git(root)
    pending = sorted((folder / date8).glob("*.json"))
    if not pending:
        return True
    try:
        git.run("fetch", "--no-tags", "origin", "main")
        base = git.run("rev-parse", "FETCH_HEAD").stdout.decode().strip()
        archive_path = f"reports/{date8}/ResultData.json"
        archive_raw = read_remote(git, base, archive_path)
        rows = index_rows(archive_raw, day)
        root_raw = read_remote(git, base, "ResultData.json")
        root_rows = decode_json(root_raw) if root_raw is not None else []
        if not isinstance(root_rows, list):
            raise PublishError("invalid root result view")
        dates = {r.get("raceDate") for r in root_rows}
        if any(not isinstance(d, str) or date.fromisoformat(d).isoformat() != d for d in dates):
            raise PublishError("invalid root result date")
        if len(dates) > 1:
            raise PublishError("mixed root result dates")
        update_root = not dates or max(dates) <= day
        if dates == {day}:
            for rid, row in index_rows(root_raw, day).items():
                rows[rid] = merge_row(rows.get(rid), row)

        acknowledged, issues = [], []
        for path in pending:
            try:
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != path.stem:
                    raise PublishError("receipt checksum mismatch")
                row = validate(decode_json(data), day)
                rid = row["raceID"]
                rows[rid] = merge_row(rows.get(rid), row)
                acknowledged.append(path)
            except (PublishError, OSError, ValueError, TypeError, KeyError) as exc:
                issues.append(str(exc))
        if not acknowledged:
            print("::error::RESULT_OUTBOX_BLOCKED:", "; ".join(issues))
            return False
        payload = encoded(ordered(rows))
        # Build a new commit on the latest main using an isolated index.
        # A non-fast-forward push leaves every receipt on disk for retry.
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            env = {"GIT_INDEX_FILE": str(Path(temp) / "index")}
            git.run("read-tree", base, env=env)
            for path in [archive_path] + (["ResultData.json"] if update_root else []):
                file = Path(temp) / "payload"
                file.write_bytes(payload)
                oid = git.run("hash-object", "-w", str(file)).stdout.decode().strip()
                git.run("update-index", "--add", "--cacheinfo", f"100644,{oid},{path}", env=env)
            tree = git.run("write-tree", env=env).stdout.decode().strip()
            if tree != git.run("rev-parse", base + "^{tree}").stdout.decode().strip():
                commit = git.run("commit-tree", tree, "-p", base, "-m",
                                 f"Publish completed KeibaAI result receipts {date8}").stdout.decode().strip()
                git.run("push", "origin", f"{commit}:refs/heads/main")
        for path in acknowledged:
            path.unlink()
        print("RESULT_OUTBOX_PUBLISHED", date8, "rows", len(rows), "remaining", len(issues), flush=True)
        if issues:
            print("::error::RESULT_OUTBOX_CONFLICT:", "; ".join(issues))
        return not issues
    except (PublishError, OSError, ValueError, TypeError, KeyError) as exc:
        print("::warning::RESULT_OUTBOX_RETAINED:", str(exc), flush=True)
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", required=True)
    parser.add_argument("--outbox", required=True)
    parser.add_argument("--attempts", type=int, default=5)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    for attempt in range(args.attempts):
        if publish(root, args.outbox, args.date):
            return 0
        if attempt + 1 < args.attempts:
            time.sleep(min(2 ** attempt, 15))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
