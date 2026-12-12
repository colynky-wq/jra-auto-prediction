"""Public JRA programme fallback. Planned times are NOT formal evidence."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import unicodedata
from bs4 import BeautifulSoup

JST = timezone(timedelta(hours=9))
VENUES = dict(zip(("札幌","函館","福島","新潟","東京","中山","中京","京都","阪神","小倉"),
                  ("01","02","03","04","05","06","07","08","09","10")))
MEETING = re.compile(r"(\d{1,2})回\s*(" + "|".join(VENUES) + r")\s*(\d{1,2})日")


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", str(text)).split())


def programme_url(date8):
    d = datetime.strptime(date8, "%Y%m%d")
    return f"https://www.jra.go.jp/keiba/calendar{d.year}/{d.year}/{d.month:02d}/{d:%m%d}.html"


def eligible_response(response):
    # An explicit denial or explanatory 400 must never trigger this fallback.
    return (response.status_code == 400 and not response.content.strip()) or (
        response.status_code in (500, 502, 503, 504))


def parse_programme(html, date8, *, classify):
    d = datetime.strptime(date8, "%Y%m%d")
    soup = BeautifulSoup(html, "html.parser")
    heading = f"{d.year}年{d.month}月{d.day}日"
    if not any(normalized(h.get_text(" ", strip=True)).startswith(heading)
               and "競馬番組" in normalized(h.get_text(" ", strip=True))
               for h in soup.find_all("h1")):
        raise ValueError("JRA programme date heading mismatch")
    groups = {}
    for table in soup.find_all("table"):
        headers = normalized(" ".join(h.get_text(" ", strip=True) for h in table.find_all("th")))
        if not all(x in headers for x in ("レース番号", "レース名", "発走時刻")):
            continue
        caption = table.find("caption")
        m = MEETING.fullmatch(normalized(caption.get_text(" ", strip=True))) if caption else None
        if m is None:
            prev = table.find_previous(string=lambda s: bool(s and MEETING.fullmatch(normalized(s))))
            m = MEETING.fullmatch(normalized(prev)) if prev else None
        if m is None:
            raise ValueError("JRA programme meeting heading missing")
        meeting, venue, day = int(m[1]), m[2], int(m[3])
        if not 1 <= meeting <= 12 or not 1 <= day <= 12 or venue in groups:
            raise ValueError("JRA programme duplicate or invalid meeting")
        races = {}
        for tr in table.find_all("tr"):
            cells = tr.find_all(["th", "td"], recursive=False)
            if not cells:
                continue
            cells = [normalized(c.get_text(" ", strip=True)) for c in cells]
            if cells[0] == "レース番号":
                continue
            if len(cells) != 3:
                raise ValueError("JRA programme row shape changed")
            number = re.fullmatch(r"(\d{1,2})レース", cells[0])
            clock = re.fullmatch(r"(\d{1,2})時(\d{1,2})分", cells[2])
            course = re.search(r"([\d,]+)\s*\((芝|ダ)(?:[^)]*)\)", cells[1])
            if not number or not clock or not course:
                raise ValueError("JRA programme row unresolved")
            n = int(number[1])
            post = d.replace(hour=int(clock[1]), minute=int(clock[2]), tzinfo=JST)
            if n in races or not 1 <= n <= 12:
                raise ValueError("JRA programme duplicate or invalid race")
            rid = f"{d.year:04d}{VENUES[venue]}{meeting:02d}{day:02d}{n:02d}"
            races[n] = {"race_id": rid, "venue": venue, "race_no": n,
                        "start_time": post.strftime("%H:%M"), "race_name": cells[1],
                        "surface": "障" if "障害" in cells[1] else course[2],
                        "distance": int(course[1].replace(",", "")),
                        "class": classify(cells[1]), "raw_text": cells[1],
                        "_schedule_source": "jra_programme_provisional"}
        if set(races) != set(range(1, 13)):
            raise ValueError("JRA programme incomplete meeting")
        if any(races[n]["start_time"] >= races[n+1]["start_time"] for n in range(1,12)):
            raise ValueError("JRA programme post times not ordered")
        groups[venue] = races
    if not 1 <= len(groups) <= 3:
        raise ValueError("JRA programme meeting count unavailable")
    return sorted((r for group in groups.values() for r in group.values()),
                  key=lambda r: (r["start_time"], r["race_id"]))


def fetch_programme(session, date8, *, classify):
    url = programme_url(date8)
    response = session.get(url, timeout=15, allow_redirects=False)
    if response.status_code != 200:
        raise RuntimeError(f"JRA programme HTTP {response.status_code}")
    from jra_entry_source import decode_jra_entry_html
    text = decode_jra_entry_html(response.content)
    if any(x in text for x in ("アクセスが集中", "ご指定のページに接続できません")):
        raise RuntimeError("JRA programme access restricted")
    return parse_programme(text, date8, classify=classify)


def require_current_entry(race, date8, evidence):
    """The actual same-day entry response must confirm provisional scheduling."""
    if race.get("_schedule_source") != "jra_programme_provisional":
        return
    if not isinstance(evidence, dict):
        raise ValueError("provisional schedule: verified current JRA entry missing")
    day = datetime.strptime(date8, "%Y%m%d").date().isoformat()
    post = datetime.fromisoformat(evidence["scheduledPostJST"])
    captured = datetime.fromisoformat(evidence["capturedAtJST"])
    if (post.tzinfo is None or captured.tzinfo is None
            or post.astimezone(JST).date().isoformat() != day
            or captured.astimezone(JST).date().isoformat() != day
            or captured >= post
            or evidence["raceID"] != race["race_id"] or evidence["raceDate"] != day
            or post.astimezone(JST).strftime("%H:%M") != race["start_time"]
            or evidence["surface"] != race["surface"]
            or evidence["distanceM"] != race["distance"]
            or evidence["raceClass"] != race["class"]
            or not re.fullmatch(r"[0-9a-f]{64}", evidence.get("sourceSHA256", ""))):
        raise ValueError("provisional schedule: actual JRA entry differs")
