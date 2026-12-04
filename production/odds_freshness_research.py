"""Read-only freshness classification from saved odds; no HTTP, no model changes."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

from win_odds_freshness import JST, MAX_AGE, parse_official_datetime

NETKEIBA = {**{k:"all_bet_v1/"+k for k in ("win","place","frame_quinella","quinella","exacta")},
            "wide":"wide_odds_live10","trio":"triple_v1/trio","trifecta":"triple_v1/trifecta"}


def classify(source, receipt):
    try:
        origin, observed = map(parse_official_datetime,(source,receipt))
    except (ValueError, TypeError):
        return {"status":"unknown","ageSeconds":None}
    age = (observed-origin).total_seconds()
    return {"status":"future_timestamp" if age < 0 else "stale" if age > MAX_AGE.total_seconds() else "fresh",
            "ageSeconds":round(age,3)}


def row(path, base, provider, kind, race_id, source, receipt):
    return {"provider":provider,"betType":kind,"raceID":race_id,
            "sourcePath":str(path.relative_to(base)),"sourceSha256":hashlib.sha256(path.read_bytes()).hexdigest(),
            "sourceUpdatedAtReported":source,"receivedAtReported":receipt,**classify(source,receipt)}


def report(root, date8):
    if not re.fullmatch(r"\d{8}",date8):
        raise ValueError("invalid date")
    base = Path(root)
    day = base/"reports"/date8
    rows, unreadable = [], []
    for kind, folder in NETKEIBA.items():
        for path in sorted((day/folder).glob("*.json")):
            try:
                d = json.loads(path.read_bytes())
                race_id = d.get("raceID") or d.get("prediction",{}).get("raceID")
                if race_id != path.stem:
                    raise ValueError("identity mismatch")
                rows.append(row(path,base,"netkeiba_api",kind,race_id,d.get("officialDatetime"),d.get("receivedAtJST") or d.get("capturedAtJST")))
                if kind == "win":
                    e = d.get("prediction",{}).get("winOddsFreshness") or {}
                    if e.get("sourceProvider") == "jra_official_web":
                        rows.append(row(path,base,"jra_official_web","win",race_id,e.get("sourceUpdatedAtJST"),e.get("receivedAtJST")))
            except (OSError, ValueError, TypeError, AttributeError):
                unreadable.append(str(path.relative_to(base)))
    for path, kind in [(day/"JRAWidePilotCapture.json","wide"),*((p,"trio") for p in (day/"jra_trio_research").glob("*.json"))]:
        if not path.exists():
            continue
        try:
            d = json.loads(path.read_bytes())
            s = d.get("officialWide") if kind=="wide" else d.get("snapshot")
            if not s:
                continue
            if s.get("status")!="verified_interim" or s.get("sourceProvider")!="jra_official_web":
                raise ValueError("not official interim")
            e = s.get("freshnessEvidence") or {}
            rows.append(row(path,base,"jra_official_web",kind,s["raceID"],e.get("sourceUpdatedAtJST"),s.get("receivedAtJST")))
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            unreadable.append(str(path.relative_to(base)))
    counts = Counter((r["provider"],r["betType"],r["status"]) for r in rows)
    return {"version":"odds-freshness-research-v1","date":date8,"researchOnly":True,
            "scope":"saved records only; missing races and unverified upstream timestamps are not success; no formal audit",
            "rows":rows,"unreadable":unreadable,
            "counts":[{"provider":p,"betType":b,"status":s,"count":n} for (p,b,s),n in sorted(counts.items())]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--date",default=datetime.now(JST).strftime("%Y%m%d"))
    p.add_argument("--root",type=Path,default=Path(__file__).resolve().parent.parent)
    p.add_argument("--summary-only",action="store_true")
    a=p.parse_args()
    d=report(a.root,a.date)
    if a.summary_only:
        d.pop("rows")
    print("ODDS_FRESHNESS_RESEARCH",json.dumps(d,ensure_ascii=False,allow_nan=False))


if __name__=="__main__":
    main()
