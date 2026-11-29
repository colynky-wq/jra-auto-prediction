"""Reserve JST capture hours for acquisition, result receipts and strict audits.

Conservative daily guard: do not infer no racing from a missing RaceData file.
Only optional derived research is deferred. Never alters capture eligibility.
"""
from datetime import datetime, time, timedelta, timezone

JST = timezone(timedelta(hours=9))
START = time(7, 30)
END = time(17, 35)


def allowed(now):
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("timezone-aware clock required")
    local = now.astimezone(JST)
    return not START <= local.time() < END


if __name__ == "__main__":
    print("allowed" if allowed(datetime.now(JST)) else "defer")
