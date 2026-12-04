"""Research-only JRA trio reader. Never substitutes for the formal netkeiba series."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import hashlib
from itertools import combinations
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup
import requests

from jra_entry_source import ACCESS_D, HEADERS, _race_id_from_url, discover_entry_url
from jra_win_odds_source import ACCESS_O, INTERIM_LABEL, ODDS_NUMBER
from jra_wide_odds_source import checked_page, verify_header, link_token, entry_numbers, horse_number
from win_odds_freshness import JST, MAX_AGE, validate_win_odds_freshness
from all_bet_forward import write_first
from formal_portfolio_capture import digest


class JRATrioOddsError(ValueError):
    pass


def parse_triples(soup, numbers):
    if (len(numbers) < 3 or len(numbers) != len(set(numbers))
            or any(type(n) is not int or not 1 <= n <= 18 for n in numbers)):
        raise JRATrioOddsError("invalid active roster")
    expected = set(combinations(sorted(numbers), 3))
    found, captions = {}, set()
    for table in soup.select("table.basic.narrow-xy.fuku3"):
        caption = table.find("caption", recursive=False)
        match = re.fullmatch(r"(\d{1,2})\s*[-－]\s*(\d{1,2})", caption.get_text(strip=True) if caption else "")
        if not match:
            raise JRATrioOddsError("invalid trio caption")
        a, b = map(int, match.groups())
        if not 1 <= a < b <= 18 or (a, b) in captions:
            raise JRATrioOddsError("invalid or duplicate trio caption")
        captions.add((a, b))
        for row in table.select("tbody tr"):
            c = horse_number(row.select_one('th[scope="row"]'))
            cells = row.find_all("td", recursive=False)
            if len(cells) != 1 or not b < c <= 18:
                raise JRATrioOddsError("invalid trio row")
            key = (a, b, c)
            price = cells[0].get_text(strip=True)
            if key not in expected:
                if price in {"", "-", "--", "―", "取消", "除外", "出走取消", "競走除外"}:
                    continue
                raise JRATrioOddsError("price outside active roster")
            if key in found or not ODDS_NUMBER.fullmatch(price) or float(price) < 1:
                raise JRATrioOddsError("duplicate or invalid trio price")
            found[key] = {"numbers": list(key), "odds": float(price)}
    if set(found) != expected:
        raise JRATrioOddsError("incomplete trio coverage")
    return [found[k] for k in sorted(found)]


def parse_trio_page(html, race_id, date8, numbers, received, *, inspect_final=False):
    soup = BeautifulSoup(html, "html.parser")
    verify_header(soup, "3連複オッズ（馬番順）", race_id, date8)
    times = [n.get_text(strip=True) for n in soup.select("div.date_line div.cell.time")
             if n.get_text(strip=True).startswith("発走時刻：")]
    labels = [n.get_text(strip=True) for n in soup.select("div.refresh_line div.cell.time")]
    match = re.fullmatch(r"発走時刻：(\d{1,2})時(\d{2})分", times[0]) if len(times) == 1 else None
    if not match or len(labels) != 1 or received.utcoffset() is None:
        raise JRATrioOddsError("missing or ambiguous clocks")
    day = datetime.strptime(date8, "%Y%m%d").date()
    post = datetime(day.year, day.month, day.day, int(match[1]), int(match[2]), tzinfo=JST)
    received = received.astimezone(JST)
    label = labels[0]
    metadata = {"schemaVersion": 1, "researchOnly": True, "betType": "trio",
                "sourceProvider": "jra_official_web", "sourceURL": ACCESS_O,
                "sourceRaceID": race_id, "sourceRaceDateJST": date8,
                "sourceDisplayLabel": label, "sourcePageSha256": hashlib.sha256(html.encode()).hexdigest(),
                "sourceHashEncoding": "decoded UTF-8 response text", "raceID": race_id,
                "raceDate": day.isoformat(), "scheduledPostJST": post.isoformat(),
                "receivedAtJST": received.isoformat()}
    if inspect_final and label == "最終オッズ":
        metadata.update(status="final_inspection", freshnessEvidence=None)
    else:
        update = INTERIM_LABEL.fullmatch(label)
        if not update or not timedelta(minutes=8) <= post-received <= timedelta(minutes=12):
            raise JRATrioOddsError("explicit interim label and T-12..T-8 receipt required")
        origin = post.replace(hour=int(update[1]), minute=int(update[2]))
        evidence = validate_win_odds_freshness(
            {**metadata, "sourceTimePrecision": "minute", "data": {"official_datetime": origin.isoformat()}}, received)
        metadata.update(status="verified_interim", freshnessEvidence=evidence)
    triples = parse_triples(soup, numbers)
    return {**metadata, "horseNumbers": sorted(numbers), "tripleCount": len(triples), "triples": triples}


def fetch_jra_trio_odds(race_id, date8, *, entry_url=None, session=None,
                        clock=lambda: datetime.now(JST), inspect_final=False, request_timeout=8):
    if not re.fullmatch(r"\d{12}", race_id) or not re.fullmatch(r"\d{8}", date8):
        raise JRATrioOddsError("invalid race identity")
    if session is None:
        with requests.Session() as client:
            return fetch_jra_trio_odds(race_id, date8, entry_url=entry_url, session=client,
                                      clock=clock, inspect_final=inspect_final, request_timeout=request_timeout)
    session.headers.update(HEADERS)
    entry_url = entry_url or discover_entry_url(race_id, date8, session, abort_on_restricted=True)
    if not entry_url or not entry_url.startswith(ACCESS_D+"?") or _race_id_from_url(entry_url, date8) != race_id:
        raise JRATrioOddsError("entry URL identity mismatch")
    entry = checked_page(session.get(entry_url, timeout=request_timeout, allow_redirects=False), "entry")
    soup = BeautifulSoup(entry, "html.parser")
    verify_header(soup, "出馬表", race_id, date8)
    numbers = entry_numbers(soup)
    token = link_token(soup, "li.odds a[onclick]", "オッズ")
    response = session.post(ACCESS_O, data={"cname": token}, headers={"Referer": entry_url},
                            timeout=request_timeout, allow_redirects=False)
    soup = BeautifulSoup(checked_page(response, "odds"), "html.parser")
    verify_header(soup, "単勝・複勝オッズ（馬番順）", race_id, date8)
    token = link_token(soup, "ul.nav.pills a[onclick]", "3連複")
    response = session.post(ACCESS_O, data={"cname": token}, headers={"Referer": ACCESS_O},
                            timeout=request_timeout, allow_redirects=False)
    receipt = clock()
    html = checked_page(response, "trio_odds")
    return {**parse_trio_page(html, race_id, date8, numbers, receipt, inspect_final=inspect_final),
            "sourceEntryURL": entry_url, "sourceEntryPageSha256": hashlib.sha256(entry.encode()).hexdigest()}


def save_research(root, snapshot, *, clock=lambda: datetime.now(JST)):
    """Write separate research evidence only; never overwrite or promote a final quote."""
    if snapshot.get("status") != "verified_interim" or snapshot.get("researchOnly") is not True:
        raise JRATrioOddsError("only verified interim research evidence can be saved")
    now = clock()
    post = datetime.fromisoformat(snapshot["scheduledPostJST"])
    receipt = datetime.fromisoformat(snapshot["receivedAtJST"])
    origin = datetime.fromisoformat(snapshot["freshnessEvidence"]["sourceUpdatedAtJST"])
    if not timedelta(minutes=8) <= post-now <= timedelta(minutes=12) or not receipt <= now or not timedelta(0) <= now-origin <= MAX_AGE:
        raise JRATrioOddsError("capture or freshness deadline exceeded")
    record = {"version": "jra-trio-research-v1", "recordedAtJST": now.isoformat(), "snapshot": snapshot}
    record["recordFingerprint"] = digest(record)
    path = Path(root) / "reports" / snapshot["sourceRaceDateJST"] / "jra_trio_research" / (snapshot["raceID"] + ".json")
    # Also enforce freshness at the final atomic link.
    deadline = min(post-timedelta(minutes=8), origin+MAX_AGE)
    return write_first(path, record, deadline, clock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--race-id", required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--entry-url")
    parser.add_argument("--inspect-final", action="store_true")
    parser.add_argument("--research-root", type=Path)
    args = parser.parse_args()
    if args.inspect_final and args.research_root:
        parser.error("final diagnostics must not be archived")
    snap = fetch_jra_trio_odds(args.race_id, args.date, entry_url=args.entry_url, inspect_final=args.inspect_final)
    if args.research_root and save_research(args.research_root, snap) is None:
        raise JRATrioOddsError("archive deadline elapsed")
    print(json.dumps(snap, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
