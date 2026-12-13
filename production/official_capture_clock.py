"""Use the already-observed official entry time when a live schedule changes."""
from datetime import timedelta
from formal_portfolio_capture import stamp


class OfficialPostChanged(ValueError):
    def __init__(self, post):
        self.start_time = post.strftime("%H:%M")
        super().__init__("formal_prediction_outside_capture_window: official entry schedule "+self.start_time)


def capture_schedule(race, evidence, day, captured, formal):
    if not evidence or "scheduledPostJST" not in evidence:
        return race
    post = stamp(evidence["scheduledPostJST"])
    observed = stamp(evidence["capturedAtJST"])
    if (evidence["raceID"] != str(race["race_id"]) or evidence["raceDate"] != day
            or post.date().isoformat() != day or observed.date()!=post.date()
            or observed > captured or observed >= post):
        raise ValueError("official entry time does not bind to this race")
    if post.strftime("%H:%M") == race["start_time"]:
        return race
    if formal and not all(timedelta(minutes=8) <= post-t <= timedelta(minutes=12)
                          for t in (observed, captured)):
        raise OfficialPostChanged(post)
    return {**race, "start_time": post.strftime("%H:%M")}
