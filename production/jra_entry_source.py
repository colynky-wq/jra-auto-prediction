# ============================================================
# KeibaAI - JRA official race-entry source
#
# Reproduces the URL-discovery and entry-table parsing pattern used by the
# successful 2026-10-11 Colab forward run. JRA accessD URLs can require an
# extra route suffix (for example /B6); constructing only the bare CNAME can
# return HTTP 200 but no race table.
# ============================================================

from __future__ import annotations

import html as html_lib
import os
import re
import unicodedata
from datetime import datetime
from time import monotonic
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlparse

import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup


JRA_HOST = "https://www.jra.go.jp"
ACCESS_D = JRA_HOST + "/JRADB/accessD.html"

# Exact seed used by the successful 2026-10-11 Colab run.
ORIGINAL_20261011_SEED = (
    ACCESS_D
    + "?CNAME="
    + "pw01dde0105202604030320261010%2FB6"
)

# Routed seeds for dates that are being forward-tested.
# A routed seed is enough to enter JRA's accessD navigation tree and discover
# the other race links for the same date. We keep one seed per venue when
# possible so the crawl does not depend on cross-venue navigation links.
KNOWN_DATE_SEEDS = {
    "20261012": [
        (
            ACCESS_D
            + "?CNAME="
            + "pw01dde0105202604050120261012%2FAC"
        ),
        (
            ACCESS_D
            + "?CNAME="
            + "pw01dde0108202604050120261012%2F8A"
        ),
    ],
}

# Historical replay safety-net. The routed suffix is part of JRA's accessD
# navigation state. This is used only if the original crawl cannot recover the
# routed URL for the already-completed replay race.
KNOWN_REPLAY_ROUTES = {
    "202608040406": (
        ACCESS_D
        + "?CNAME="
        + "pw01dde0108202604040620261011%2FE3"
    ),
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/140.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en;q=0.8",
}


def decode_jra_entry_html(raw: bytes) -> str:
    """Decode declared Japanese HTML without trusting statistical guesses.

    The HTTP body may be Windows-31J even when apparent_encoding reports
    a Western single-byte codec. Reject undecodable bytes instead of
    passing replacement characters into horse and jockey identities.
    """
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="strict")
    match = re.search(rb"<meta\b[^>]*charset\s*=\s*['\"]?\s*([a-zA-Z0-9_-]+)", raw[:8192], re.I)
    declared = match[1].decode("ascii").lower() if match else ""
    if declared in {"shift_jis", "shift-jis", "sjis", "cp932", "windows-31j", "ms932", "x-sjis"}:
        return raw.decode("cp932", errors="strict")
    if declared in {"utf-8", "utf8"}:
        return raw.decode("utf-8", errors="strict")
    if declared in {"euc-jp", "euc_jp"}:
        return raw.decode("euc_jp", errors="strict")
    try:
        return raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return raw.decode("cp932", errors="strict")


def _make_direct_entry_url(race_id: str, date8: str) -> str:
    rid = str(race_id).zfill(12)
    year = rid[0:4]
    venue = rid[4:6]
    meeting = rid[6:8]
    day = rid[8:10]
    race_no = rid[10:12]

    cname = (
        "pw01dde01"
        + venue
        + year
        + meeting
        + day
        + race_no
        + date8
    )

    return ACCESS_D + "?" + urlencode({"CNAME": cname})


def _get_cname(url: str) -> str:
    try:
        parsed = urlparse(url)
        q = parse_qs(parsed.query)
        cname = q.get("CNAME", [""])[0]
        return unquote(cname or "")
    except Exception:
        return ""


def _has_route_suffix(url: str) -> bool:
    """True when CNAME ends with JRA accessD route state such as /E3."""
    cname = _get_cname(url)
    return bool(re.search(r"/[0-9A-Za-z]{2}$", cname))


def _race_id_from_url(url: str, date8: str) -> str | None:
    try:
        cname = _get_cname(url)
        if not cname:
            return None

        m = re.search(
            r"pw01dde(?:01|10)"
            r"(\d{2})"
            r"(\d{4})"
            r"(\d{2})"
            r"(\d{2})"
            r"(\d{2})"
            r"(\d{8})",
            cname,
        )
        if not m:
            return None

        venue = m.group(1)
        year = m.group(2)
        meeting = m.group(3)
        day = m.group(4)
        race_no = m.group(5)
        found_date8 = m.group(6)

        if found_date8 != date8:
            return None

        return year + venue + meeting + day + race_no

    except Exception:
        return None


def _extract_accessd_urls(page_url: str, text: str) -> list[str]:
    soup = BeautifulSoup(text, "html.parser")
    found_urls = [page_url]

    for a in soup.find_all("a", href=True):
        href = str(a.get("href", ""))
        if "accessD.html" not in href or not re.search(r"pw01dde(?:01|10)", href):
            continue
        found_urls.append(urljoin(page_url, href))

    raw = html_lib.unescape(text)
    patterns = re.findall(
        r'[^"\']*accessD\.html\?CNAME=pw01dde(?:01|10)[^"\']+',
        raw,
    )

    for p in patterns:
        p = p.strip()
        if p.startswith("http"):
            u = p
        else:
            pos = p.find("accessD.html")
            if pos < 0:
                continue
            u = urljoin(ACCESS_D, p[pos:])
        found_urls.append(u)

    # JRA's homepage stores the current entry calendar in doAction calls,
    # rather than ordinary href links. Recover only observed official tokens.
    for token in re.findall(r"(?:pw01dli00|pw01dde(?:01|10)\d+)(?:/|%2[Ff])[0-9A-Za-z]{2}", raw):
        found_urls.append(ACCESS_D + "?" + urlencode({"CNAME": unquote(token)}))

    return list(dict.fromkeys(found_urls))


def _prefer_url(existing: str | None, candidate: str) -> str:
    """Prefer a routed accessD URL over a bare CNAME URL."""
    if not existing:
        return candidate
    if _has_route_suffix(candidate) and not _has_route_suffix(existing):
        return candidate
    return existing


class JRAEntryUnavailable(RuntimeError):
    """Entry table unavailable after the existing route checks."""


class JRAEntryAccessRestricted(RuntimeError):
    """Official access restriction observed during public route discovery."""


def _entry_request_timeout(deadline: float | None) -> float:
    if deadline is None:
        return 20
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise JRAEntryUnavailable("jra_entry_navigation_budget_elapsed")
    return min(8, remaining)


def discover_entry_url(
    race_id: str,
    date8: str,
    session: requests.Session,
    *,
    abort_on_restricted: bool = False,
    request_deadline: float | None = None,
) -> str | None:
    """Discover the routed JRA accessD URL for one race.

    JRA accessD pages carry a short route-state suffix in CNAME. A bare CNAME
    may return HTTP 200 while containing no race table, so the final URL must
    be a routed URL.
    """

    target = str(race_id).zfill(12)
    direct = _make_direct_entry_url(target, date8)

    if date8 == "20261011":
        queue = [ORIGINAL_20261011_SEED]
        max_pages = 12
    elif date8 in KNOWN_DATE_SEEDS:
        queue = list(KNOWN_DATE_SEEDS[date8])
        max_pages = 32
        print("JRA discovery using routed date seeds:", len(queue), date8)
    else:
        # Discover the current entry calendar from JRA's homepage. A bare
        # per-race CNAME by itself can return a parameter-error page.
        queue = [JRA_HOST + "/", direct]
        max_pages = 16

    visited: set[str] = set()
    url_map: dict[str, str] = {}
    navigation_fields: dict[str, str] = {}
    navigation_cname_field: str | None = None

    while queue and len(visited) < max_pages:
        page_url = queue.pop(0)
        if page_url in visited:
            continue
        visited.add(page_url)

        timeout = _entry_request_timeout(request_deadline)
        try:
            cname = _get_cname(page_url)
            request_options = {"timeout": timeout}
            if abort_on_restricted:
                # Do not follow a redirect during opt-in odds research.
                # Preserve the old Session API for ordinary entry discovery.
                request_options["allow_redirects"] = False
            if re.fullmatch(r"pw01dli00/[0-9A-Za-z]{2}", cname) and navigation_cname_field:
                # JRA's public calendar is a form navigation. GET returns a
                # parameter-error page; use the exact field name from its form.
                r = session.post(ACCESS_D, data={**navigation_fields, navigation_cname_field: cname},
                                 headers={"Referer": JRA_HOST + "/"}, **request_options)
            else:
                r = session.get(page_url, **request_options)
            print(
                "JRA discovery HTTP:",
                r.status_code,
                "bytes:",
                len(r.content),
                "routed:",
                _has_route_suffix(page_url),
                "url:",
                page_url,
            )
            if abort_on_restricted and (r.status_code in (401, 403, 429, 451)
                                        or 300 <= r.status_code < 400):
                raise JRAEntryAccessRestricted(
                    f"jra_navigation_access_restricted_http_{r.status_code}")
            if r.status_code != 200:
                continue

            text = decode_jra_entry_html(r.content)
            if abort_on_restricted and any(message in text for message in (
                    "アクセスが集中", "ご指定のページに接続できません")):
                raise JRAEntryAccessRestricted("jra_navigation_access_restricted_page")
            form = BeautifulSoup(text, "html.parser").find("form", id="commForm01")
            if form:
                field = form.find("input", id="cname")
                if field and field.get("name"):
                    navigation_cname_field = str(field["name"])
                    navigation_fields = {str(item["name"]): str(item.get("value") or "")
                                         for item in form.find_all("input") if item.get("name")}
            found_urls = _extract_accessd_urls(page_url, text)

            for u in found_urls:
                rid = _race_id_from_url(u, date8)
                if rid:
                    url_map[rid] = _prefer_url(url_map.get(rid), u)

            # Stop early as soon as the target routed URL is found.
            current_target = url_map.get(target)
            if current_target and _has_route_suffix(current_target):
                print("JRA discovered routed target URL:", current_target)
                return current_target

            for u in found_urls:
                rid = _race_id_from_url(u, date8)
                cname = _get_cname(u)
                navigation = bool(re.fullmatch(r"pw01dli00/[0-9A-Za-z]{2}", cname))
                if (rid or navigation) and u not in visited and u not in queue:
                    queue.append(u)

        except JRAEntryAccessRestricted:
            raise
        except Exception as e:
            print("JRA discovery warning:", repr(e))
            continue

    print("JRA discovered race URLs:", len(url_map))

    discovered = url_map.get(target)
    if discovered and _has_route_suffix(discovered):
        print("JRA discovered routed target URL:", discovered)
        return discovered

    # For the already-completed historical replay only, use the exact routed
    # URL if JRA's navigation crawl no longer exposes the old route token.
    override = KNOWN_REPLAY_ROUTES.get(target)
    if date8 == "20261011" and override:
        print("JRA replay routed URL fallback:", override)
        return override

    if discovered:
        print("JRA only found bare target URL; not accepting as entry page:", discovered)

    return None


def _parse_entry_table(
    text: str,
    race_id: str,
) -> pd.DataFrame:
    soup = BeautifulSoup(text, "html.parser")
    table = soup.find("table")
    if table is None:
        raise RuntimeError("tableなし")

    rows = []

    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 4:
            continue

        uma_raw = tds[1].get_text(" ", strip=True)
        um = re.search(r"\d+", uma_raw)
        if not um:
            continue

        uma = int(um.group())
        if uma < 1 or uma > 18:
            continue

        info_td = tds[2]
        info_text = re.sub(
            r"\s+",
            " ",
            info_td.get_text(" ", strip=True),
        )

        links = [
            a.get_text(" ", strip=True)
            for a in info_td.find_all("a")
            if a.get_text(" ", strip=True)
        ]

        horse_name = links[0] if links else ""

        if not horse_name:
            m_name = re.match(
                r"^(.*?)\s*\d+(?:\.\d+)?\s*\(\s*\d+番人気",
                info_text,
            )
            if m_name:
                horse_name = m_name.group(1).strip()

        if not horse_name:
            continue

        # Debutants have a published weight with no previous-race difference.
        weight_text = unicodedata.normalize("NFKC", info_text).replace("−", "-")
        m_weight = re.search(
            r"(?<![\d.])(\d{3})\s*kg\s*\(\s*([+-]?\d+|初出走)\s*\)",
            weight_text,
        )
        body_weight = int(m_weight.group(1)) if m_weight else np.nan
        diff = int(m_weight.group(2)) if m_weight and m_weight.group(2) != "初出走" else np.nan

        trainer_full = None

        # Current JRA pages expose trainers in p.trainer. Local/NAR trainers
        # are labelled 本会外 and are not links, so previous-anchor lookup
        # can accidentally return the horse-name link.
        trainer_node = info_td.select_one("p.trainer")
        if trainer_node is not None:
            division_node = trainer_node.select_one(".division")
            if division_node is not None:
                division_node.extract()
            trainer_full = trainer_node.get_text(" ", strip=True) or None
        else:
            # Historical-layout fallback kept for replay pages.
            affiliation_node = info_td.find(
                string=re.compile(r"\(\s*(美浦|栗東|本会外)\s*\)")
            )
            if affiliation_node is not None:
                trainer_a = affiliation_node.find_previous("a")
                if trainer_a is not None and info_td in trainer_a.parents:
                    trainer_full = trainer_a.get_text(" ", strip=True)

        sex_td = tds[3]
        sex_text = re.sub(
            r"\s+",
            " ",
            sex_td.get_text(" ", strip=True),
        )

        m_age = re.search(
            r"(牡|牝|せん|セン|セ)\s*(\d+)",
            sex_text,
        )
        if not m_age:
            raise RuntimeError(
                f"性齢解析失敗 馬番{uma}: {sex_text}"
            )
        age = int(m_age.group(2))

        m_kg = re.search(
            r"(\d+(?:\.\d+)?)\s*kg",
            sex_text,
        )
        if not m_kg:
            raise RuntimeError(
                f"斤量解析失敗 馬番{uma}: {sex_text}"
            )
        carried_weight = float(m_kg.group(1))

        jockey_links = [
            a.get_text(" ", strip=True)
            for a in sex_td.find_all("a")
            if a.get_text(" ", strip=True)
        ]

        if jockey_links:
            jockey_full = jockey_links[-1]
        else:
            jockey_full = re.sub(
                r"^.*?\d+(?:\.\d+)?\s*kg",
                "",
                sex_text,
            ).strip()

        rows.append(
            {
                "レースID": str(race_id).zfill(12),
                "馬番": uma,
                "馬名": horse_name,
                "年齢": age,
                "斤量": carried_weight,
                "騎手_JRA": jockey_full,
                "調教師_JRA": trainer_full,
                "馬体重": body_weight,
                "増減": diff,
            }
        )

    d = pd.DataFrame(rows)
    if d.empty:
        raise RuntimeError("出走馬解析0頭")

    return (
        d.sort_values("馬番")
        .drop_duplicates("馬番", keep="last")
        .reset_index(drop=True)
    )


def fetch_entry_table(
    race_id: str,
    date8: str,
    jst,
    *,
    observe_win_odds_navigation: bool = False,
    read_only_snapshot: bool = False,
):
    """Return (DataFrame, fetch_time, actual_url), matching Colab contract."""

    session = requests.Session()
    session.headers.update(HEADERS)

    # In the fallback path this is additional work after rejecting netkeiba.
    # Cap navigation time so failures cannot hold up other races for minutes.
    deadline = monotonic() + 20 if observe_win_odds_navigation else None
    options = {"request_deadline": deadline} if deadline is not None else {}
    discovered = discover_entry_url(race_id, date8, session, abort_on_restricted=True, **options)
    direct = _make_direct_entry_url(race_id, date8)

    urls: list[str] = []
    if discovered:
        urls.append(discovered)
    if direct not in urls:
        urls.append(direct)

    last_error = None

    for url in urls:
        timeout = _entry_request_timeout(deadline)
        try:
            options = {"allow_redirects": False} if observe_win_odds_navigation else {}
            r = session.get(url, timeout=timeout, **options)
            fetch_time = pd.Timestamp(datetime.now(jst))

            print("JRA entry URL:", url)
            print("JRA entry HTTP:", r.status_code, "bytes:", len(r.content))

            if (r.status_code in (401, 403, 429, 451)
                    or (observe_win_odds_navigation and 300 <= r.status_code < 400)):
                raise JRAEntryAccessRestricted(f"jra_entry_access_restricted_http_{r.status_code}")
            if r.status_code != 200:
                last_error = f"HTTP={r.status_code}"
                continue

            text = decode_jra_entry_html(r.content)
            if any(message in text for message in ("アクセスが集中", "ご指定のページに接続できません")):
                raise JRAEntryAccessRestricted("jra_entry_access_restricted_page")
            d = _parse_entry_table(text, race_id)
            if read_only_snapshot:
                # The early trial reuses this exact page and must not write the
                # formal prerace snapshot or trigger another research pipeline.
                d.attrs["entryHTML"] = text
                return d, fetch_time, url
            if observe_win_odds_navigation:
                # Reuse the entry page already needed by the model. No second
                # navigation crawl and no guessed odds link for the fallback.
                from jra_win_odds_source import JRAWinOddsError, discover_win_odds_cname
                try:
                    d.attrs["jraWinOddsNavigation"] = (url, discover_win_odds_cname(text))
                except JRAWinOddsError as exc:
                    print("JRA_WIN_ODDS_NAVIGATION_UNAVAILABLE", race_id, str(exc))

            # Optional metadata only. A research-parser failure must never
            # change the existing model input or block app predictions.
            try:
                from all_bet_entry import parse_entry
                d.attrs['allBetEntryEvidence'] = parse_entry(
                    text, str(race_id), date8, url, fetch_time.to_pydatetime(), d)
            except Exception as exc:
                print('ALL_BET_ENTRY_METADATA_UNAVAILABLE', type(exc).__name__)

            print("JRA official entry parsed:", len(d))
            if os.environ.get("KEIBAAI_CAPTURE_PRERACE", "").lower() in {"true", "1"}:
                try:
                    from prerace_snapshot_runtime import persist_snapshot
                    # Validate capture before any optional extra request or write.
                    from prerace_snapshot_runtime import parse_snapshot
                    parse_snapshot(text, race_id, date8, url, fetch_time.to_pydatetime(), d)
                    track = None
                    if not observe_win_odds_navigation:
                        try:
                            from track_observation_runtime import fetch_track_observation
                            track = fetch_track_observation(session, str(race_id)[4:6], date8)
                        except Exception as exc:
                            print("PRERACE_TRACK_UNAVAILABLE", race_id, str(exc))
                            from pace_recording_events import record_event
                            record_event(str(race_id), date8, "track_unavailable", exc)
                    saved = persist_snapshot(text, race_id, date8, url, fetch_time.to_pydatetime(), d, track_observation=track)
                    if saved: print("PRERACE_SNAPSHOT_SAVED", race_id, saved.name)
                    try:
                        from pace_prospective_runtime import record_latest_snapshot_prediction
                        prediction=record_latest_snapshot_prediction(str(race_id), date8)
                        if prediction: print("RESEARCH_PACE_RECORDED", race_id, prediction.name)
                    except Exception as exc:
                        print("RESEARCH_PACE_SKIPPED", race_id, str(exc))
                        from pace_recording_events import record_event
                        record_event(str(race_id), date8, "prediction_failed", exc)
                except Exception as exc:
                    print("PRERACE_SNAPSHOT_SKIPPED", race_id, str(exc))
                    from pace_recording_events import record_event
                    record_event(str(race_id), date8, "capture_failed", exc)
            return d, fetch_time, url

        except JRAEntryAccessRestricted:
            raise
        except Exception as e:
            last_error = str(e)
            print("JRA entry parse warning:", last_error)

    raise JRAEntryUnavailable(
        f"JRA出馬表取得失敗: {race_id} / {last_error}"
    )
