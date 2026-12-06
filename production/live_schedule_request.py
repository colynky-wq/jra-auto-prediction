"""Bounded recovery for the race-list bootstrap only.

An empty HTTP 400 was observed after a successful earlier calendar check.
It is ambiguous, not proof of a transient server error. Retry the identical
public request at most twice; never retry explicit denials here.
"""
from __future__ import annotations

import time

RACE_LIST_URL = "https://race.netkeiba.com/top/race_list_sub.html"
EMPTY_400_DELAYS = (30, 120)


def request_race_list(session, date8, *, recover_empty_400=False, sleep=time.sleep):
    """Return the actual response, never a fabricated or cached schedule."""
    for attempt in range(len(EMPTY_400_DELAYS) + 1):
        response = session.get(RACE_LIST_URL, params={"kaisai_date": date8}, timeout=30)
        print("race-list HTTP:", response.status_code, "bytes:", len(response.content),
              "url:", response.url)
        if (not recover_empty_400 or response.status_code != 400
                or response.content.strip() or attempt == len(EMPTY_400_DELAYS)):
            return response
        delay = EMPTY_400_DELAYS[attempt]
        print("LIVE_SCHEDULE_EMPTY_400_RETRY", date8, "delay_seconds=", delay,
              "attempt=", attempt + 1, flush=True)
        sleep(delay)
    raise AssertionError("unreachable")
