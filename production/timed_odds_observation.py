"""Opt-in, independent T30/T20 research receipts. Never formal evidence.

One bounded existing-provider request per call, no retry or late backfill.
The monitor does not call this unless explicitly enabled by deployment.
"""
from datetime import date, datetime, timedelta, timezone
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import subprocess
import sys
from urllib.error import HTTPError

JST = timezone(timedelta(hours=9))
VERSION = "timed-odds-observation-v1"
DIRECTORY = "timed_odds_observations_v1"
STAGES = {"T30": 30, "T20": 20}
POOLS = {"win": 1, "place": 2, "frame_quinella": 3, "quinella": 4,
         "wide": 5, "exacta": 6, "trio": 7, "trifecta": 8}
MAX_BYTES = 2_000_000
MAX_AGE = timedelta(minutes=30)
REQUEST_MARGIN = timedelta(seconds=15)
REFUSED = {401, 403, 429, 451}
REFUSAL_EXIT = {401: 41, 403: 43, 429: 49, 451: 51}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(item):
    return json.dumps(item, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode()


def aware(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("timezone-aware clock required")
    return value.astimezone(JST)


def parse_stamp(value):
    return aware(datetime.fromisoformat(value))


def source_stamp(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?", value):
        raise ValueError("unknown provider timestamp")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (dt.replace(tzinfo=JST) if dt.tzinfo is None else aware(dt))


def post_for(day8, race):
    if not re.fullmatch(r"[0-9]{8}", day8):
        raise ValueError("invalid day")
    rid = race["race_id"]
    if not isinstance(rid, str) or not re.fullmatch(r"[0-9]{12}", rid) or rid[:4] != day8[:4]:
        raise ValueError("invalid race ID")
    if not re.fullmatch(r"\d{2}:\d{2}", race["start_time"]):
        raise ValueError("invalid scheduled post")
    return datetime.strptime(day8 + race["start_time"], "%Y%m%d%H:%M").replace(tzinfo=JST)


def in_stage(stage, post, now):
    remaining = (post - now).total_seconds() / 60.0
    return now.date() == post.date() and abs(remaining - STAGES[stage]) <= 2.0


def relpath(day8, rid, stage, pool, kind):
    if stage not in STAGES or pool not in POOLS or kind not in {"claim", "receipt"}:
        raise ValueError("invalid record kind/stage/pool")
    if not re.fullmatch(r"[0-9]{8}", day8) or not re.fullmatch(r"[0-9]{12}", rid):
        raise ValueError("invalid identity")
    return f"reports/{day8}/{DIRECTORY}/{rid}/{stage}/{pool}/{kind}.json"


def envelope(kind, fields):
    item = {"version": VERSION, "kind": kind, "researchOnly": True,
            "eligibleForFormalValidation": False, **fields}
    item["recordFingerprint"] = digest(canonical(item))
    return item


def atomic_first(path, item):
    """Atomic, durable exclusive claim/receipt. Never overwrite other bytes."""
    from capture_integrity_runtime import fsync_directory
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = canonical(item) + b"\n"
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".timed-", delete=False) as f:
            tmp = Path(f.name)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            # Even identical claims must not authorize a second source request.
            return False
        fsync_directory(path.parent)
        return True
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def decode_source(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            if k in out:
                raise ValueError("duplicate source key")
            out[k] = v
        return out
    def reject(token):
        raise ValueError("nonfinite source number")
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=reject)


def classify(claim, request_started, received, raw, transport_status):
    post = parse_stamp(claim["scheduledPostJST"])
    received = parse_stamp(received)
    started = None if request_started is None else parse_stamp(request_started)
    timing = ("inside_window" if started is not None and started <= received
              and in_stage(claim["stage"],post,started) and in_stage(claim["stage"],post,received)
              else "outside_window")
    out = {"timingStatus": timing, "freshnessStatus": "unavailable",
           "sourceUpdatedAtReported": None, "sourceAgeSeconds": None,
           "poolRowCount": None, "coverageStatus": "not_independently_verified",
           "sourceIdentityStatus": "request_bound_only"}
    if transport_status != "received":
        return out
    try:
        payload = decode_source(raw)
        if not isinstance(payload, dict):
            raise ValueError("source object required")
        data = payload["data"]
        table = data["odds"][str(POOLS[claim["betType"]])]
        if payload.get("status") != "middle" or not isinstance(table, dict) or not table:
            raise ValueError("interim pool unavailable")
        # Reject an explicit conflicting source identity if present. Absence
        # only leaves request-bound identity, never a verified complete pool.
        for owner in (payload, data):
            for key in ("race_id", "raceID", "raceId"):
                if key in owner and str(owner[key]) != claim["raceID"]:
                    out["sourceIdentityStatus"] = "explicit_identity_mismatch"
                    raise ValueError("source identity mismatch")
        out["poolRowCount"] = len(table)
        out["sourceUpdatedAtReported"] = data.get("official_datetime")
        origin = source_stamp(data.get("official_datetime"))
        age = (received - origin).total_seconds()
        out["sourceAgeSeconds"] = age
        out["freshnessStatus"] = ("future_timestamp" if age < 0 else
                                  "wrong_day_timestamp" if origin.date() != post.date() else
                                  "stale" if received-origin > MAX_AGE else "fresh_timestamp_only")
    except (ValueError, TypeError, KeyError, AttributeError):
        out["freshnessStatus"] = "invalid_or_unavailable_source"
    return out


def make_claim(day8, race, stage, pool, now):
    post, now = post_for(day8, race), aware(now)
    if not in_stage(stage, post, now):
        raise ValueError("request outside research observation window")
    return envelope("claim", {"raceDate": post.date().isoformat(), "raceID": race["race_id"],
        "scheduledPostJST": post.isoformat(), "stage": stage, "betType": pool,
        "provider": "netkeiba_api", "claimedAtJST": now.isoformat()})


def make_receipt(claim, request_started, received, raw, transport_status, http_status=None):
    received = aware(received)
    claimed = parse_stamp(claim["claimedAtJST"])
    started = None if request_started is None else aware(request_started)
    if received < claimed or (started is not None and not claimed <= started <= received):
        raise ValueError("invalid claim/request/receipt order")
    if (started is None) != (transport_status == "not_requested_due_to_clock"):
        raise ValueError("request clock/status mismatch")
    if raw is not None and (not isinstance(raw, bytes) or len(raw) > MAX_BYTES):
        raise ValueError("bounded original response bytes required")
    if (transport_status == "received") != (raw is not None):
        raise ValueError("receipt bytes/status mismatch")
    if transport_status not in {"received","provider_access_refused","transport_failure","transport_timeout","response_too_large","not_requested_due_to_clock"}:
        raise ValueError("unrecognized transport status")
    if http_status is not None and (type(http_status) is not int or not 100 <= http_status <= 599):
        raise ValueError("invalid HTTP status")
    if (transport_status == "provider_access_refused") != (http_status in REFUSED):
        raise ValueError("HTTP refusal status mismatch")
    return envelope("receipt", {"claim": claim, "requestStartedAtJST": started.isoformat() if started else None, "receivedAtJST": received.isoformat(),
        "transportStatus": transport_status, "httpStatus": http_status,
        "sourceRawSha256": digest(raw) if raw is not None else None,
        "originalBytesBase64": base64.b64encode(raw).decode("ascii") if raw is not None else None,
        "quality": classify(claim, started.isoformat() if started else None, received.isoformat(), raw, transport_status)})


def validate_record(path, raw, expected_day8):
    """Path, claim, raw bytes, derived quality and promotion flags all bound."""
    parts = PurePosixPath(path).parts
    if (len(parts) != 7 or parts[:3] != ("reports", expected_day8, DIRECTORY)
            or parts[-1] not in {"claim.json", "receipt.json"}):
        raise ValueError("invalid timed record path")
    rid, stage, pool, name = parts[3:]
    if relpath(expected_day8,rid,stage,pool,name[:-5]) != path:
        raise ValueError("timed record identity mismatch")
    if len(raw)>MAX_BYTES*2:
        raise ValueError("timed observation envelope too large")
    item = decode_source(raw)
    claim = item if name == "claim.json" else item["claim"]
    race = {"race_id":rid,"start_time":parse_stamp(claim["scheduledPostJST"]).strftime("%H:%M")}
    wanted = make_claim(expected_day8,race,stage,pool,parse_stamp(claim["claimedAtJST"]))
    if claim != wanted:
        raise ValueError("claim fingerprint/identity mismatch")
    if name == "claim.json":
        return item
    b64 = item["originalBytesBase64"]
    body = None if b64 is None else base64.b64decode(b64, validate=True)
    wanted = make_receipt(claim,None if item["requestStartedAtJST"] is None else parse_stamp(item["requestStartedAtJST"]),parse_stamp(item["receivedAtJST"]),body,item["transportStatus"],item["httpStatus"])
    if wanted != item:
        raise ValueError("receipt fingerprint/quality mismatch")
    return item


def source_blocked(root, day8):
    """An ambiguous interrupted request or explicit refusal stops this pilot."""
    folder = Path(root) / "reports" / day8 / DIRECTORY
    if any(not receipt.with_name("claim.json").exists()
           for receipt in folder.glob("*/*/*/receipt.json")):
        return True
    for claim in folder.glob("*/*/*/claim.json"):
        receipt = claim.with_name("receipt.json")
        if not receipt.exists():
            return True
        try:
            c = validate_record(claim.relative_to(root).as_posix(), claim.read_bytes(), day8)
            r = validate_record(receipt.relative_to(root).as_posix(), receipt.read_bytes(), day8)
            if r["claim"] != c or r["transportStatus"] == "provider_access_refused":
                return True
        except (ValueError, KeyError, TypeError, OSError):
            return True
    return False


def choose_due(root, day8, races, now, pools=("win",), worker_deadline=None):
    """Protect all formal/recovery windows, rather than competing with them."""
    now=aware(now)
    if worker_deadline is not None and aware(worker_deadline)-now < REQUEST_MARGIN:
        return None
    if any(pool not in POOLS for pool in pools):
        raise ValueError("unknown pool")
    posts=[(post_for(day8,r),r) for r in races if r.get("surface") in {"芝","ダ"}
           and "障害" not in str(r.get("race_name",""))]
    if any(5*60 <= (post-now).total_seconds() <= 12*60+REQUEST_MARGIN.total_seconds()
           for post,_ in posts):
        return None
    for post,race in sorted(posts,key=lambda x:(x[0],x[1]["race_id"])):
        for stage in STAGES:
            if not in_stage(stage,post,now) or (post-now).total_seconds() < (STAGES[stage]-2)*60+REQUEST_MARGIN.total_seconds():
                continue
            for pool in pools:
                path=Path(root)/relpath(day8,race["race_id"],stage,pool,"claim")
                if not path.exists() and not path.with_name("receipt.json").exists():
                    return None if source_blocked(root,day8) else (race,stage,pool)
    return None


def collect_due(root, day8, races, *, clock, fetch, enabled=False,
                pools=("win",), worker_deadline=None):
    """Exactly one attempt per eligible stage and pool; opt-in only."""
    if not enabled:
        return None
    chosen=choose_due(root,day8,races,clock(),pools,worker_deadline)
    if chosen is None:
        return None
    race,stage,pool=chosen
    now=aware(clock())
    # Recheck all timing guards immediately before committing the claim.
    if choose_due(root,day8,races,now,pools,worker_deadline) != chosen:
        return None
    claim=make_claim(day8,race,stage,pool,now)
    cpath=Path(root)/relpath(day8,race["race_id"],stage,pool,"claim")
    if not atomic_first(cpath,claim):
        return None
    raw=None; http_status=None
    started=aware(clock())
    post=post_for(day8,race)
    # The claim itself may take time to fsync. Do not issue the request if
    # the clock moved into a protected interval or the research window closed.
    protected=any(5*60 <= (post_for(day8,r)-started).total_seconds()
                  <= 12*60+REQUEST_MARGIN.total_seconds()
                  for r in races if r.get("surface") in {"芝","ダ"}
                  and "障害" not in str(r.get("race_name","")))
    if (protected or not in_stage(stage,post,started)
            or (post-started).total_seconds() < (STAGES[stage]-2)*60+REQUEST_MARGIN.total_seconds()
            or (worker_deadline is not None and aware(worker_deadline)-started<REQUEST_MARGIN)):
        started=None; status="not_requested_due_to_clock"
    else:
        try:
            raw=fetch(race["race_id"],pool)
            if not isinstance(raw,bytes) or len(raw)>MAX_BYTES:
                raw=None; status="response_too_large"
            else:
                status="received"
        except HTTPError as exc:
            http_status=exc.code
            status="provider_access_refused" if exc.code in REFUSED else "transport_failure"
        except subprocess.TimeoutExpired:
            status="transport_timeout"
        except Exception:
            status="transport_failure"
    receipt=make_receipt(claim,started,clock(),raw,status,http_status)
    path=Path(root)/relpath(day8,race["race_id"],stage,pool,"receipt")
    if not atomic_first(path,receipt):
        raise ValueError("timed receipt already exists")
    return path


def coverage_report(root,day8,races,now,pools=("win",)):
    """Read-only stage coverage; expected missing and held remain explicit."""
    from collections import Counter
    now=aware(now)
    report={stage:Counter() for stage in STAGES}
    seen=set()
    for race in races:
        if race.get("surface") not in {"芝","ダ"} or "障害" in str(race.get("race_name","")):
            continue
        post=post_for(day8,race); rid=race["race_id"]
        if rid in seen:raise ValueError("duplicate scheduled race")
        seen.add(rid)
        for stage,center in STAGES.items():
            for pool in pools:
                cpath=Path(root)/relpath(day8,rid,stage,pool,"claim")
                rpath=cpath.with_name("receipt.json")
                counts=report[stage];counts["expected"]+=1
                if not cpath.exists() and not rpath.exists():
                    remaining=(post-now).total_seconds()/60
                    status=("waiting" if remaining>center+2 else "window_open"
                            if remaining>=center-2 else "missing_after_window")
                else:
                    try:
                        c=validate_record(cpath.relative_to(root).as_posix(),cpath.read_bytes(),day8)
                        if parse_stamp(c["claimedAtJST"])>now:
                            raise ValueError("future claim")
                        if parse_stamp(c["scheduledPostJST"])!=post:
                            status="schedule_changed"
                        elif not rpath.exists():
                            status="claim_without_receipt"
                        else:
                            r=validate_record(rpath.relative_to(root).as_posix(),rpath.read_bytes(),day8)
                            if c!=r["claim"] or parse_stamp(r["receivedAtJST"])>now:
                                raise ValueError("claim mismatch or future receipt")
                            if r["transportStatus"]!="received":
                                status=r["transportStatus"]
                            elif r["quality"]["timingStatus"]!="inside_window":
                                status="outside_window"
                            else:
                                status=r["quality"]["freshnessStatus"]
                    except (ValueError,OSError,KeyError,TypeError,AttributeError):
                        status="invalid_evidence"
                counts[status]+=1
    return {"version":VERSION, "day":day8, "asOfJST":now.isoformat(),
            "researchOnly":True, "formalEligibilityDetermined":False,
            "racesInScope":len(seen), "pools":list(pools),
            "stageCounts":{stage:dict(c) for stage,c in report.items()}}


def fetch_existing_netkeiba(rid,pool):
    """Bound the existing helper by a hard wall-clock process deadline."""
    if not re.fullmatch(r"[0-9]{12}",rid) or pool not in POOLS:
        raise ValueError("invalid request identity")
    result=subprocess.run([sys.executable,str(Path(__file__).resolve()),"--source-child",rid,pool],
                          capture_output=True,timeout=8,check=False)
    code_by_exit={v:k for k,v in REFUSAL_EXIT.items()}
    if result.returncode in code_by_exit:
        # Preserve the actual refusal code; no alternate route or retry.
        raise HTTPError("https://race.netkeiba.com/",code_by_exit[result.returncode],"provider access refused",{},None)
    if result.returncode!=0:
        raise OSError("bounded source request failed")
    if len(result.stdout)>MAX_BYTES:
        raise ValueError("source response too large")
    return result.stdout


def _source_child(rid,pool):
    from triple_forward import request_bytes
    if not re.fullmatch(r"[0-9]{12}",rid) or pool not in POOLS:
        return 1
    url=(f"https://race.netkeiba.com/api/api_get_jra_odds.html?race_id={rid}"
         f"&type={POOLS[pool]}&action=init&compress=0&output=json")
    try:
        body=request_bytes(url)
        sys.stdout.buffer.write(body)
    except HTTPError as exc:
        return REFUSAL_EXIT.get(exc.code,1)
    except Exception:
        return 1
    return 0


if __name__=="__main__":
    # No CLI invocation without explicit source child arguments.
    if len(sys.argv)!=4 or sys.argv[1]!="--source-child":
        raise SystemExit("internal opt-in observer child only")
    raise SystemExit(_source_child(sys.argv[2],sys.argv[3]))
