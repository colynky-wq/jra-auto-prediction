from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from timed_schedule_preflight import (
    JST, audit, continuous_opportunity, due_bounds, protected, replay, schedule_from_fixture,
)
from timed_odds_observation import collect_due, STAGES

DAY = "20261219"
H = datetime(2026,12,19,10,0,tzinfo=JST)
def rows(times):
    return [(H + timedelta(minutes=m), f"2026060501{i+1:02d}") for i,m in enumerate(times)]


class SchedulePreflightTest(unittest.TestCase):
    def test_one_race_has_both_stages(self):
        r = replay(H-timedelta(hours=1), rows([0]))
        self.assertEqual([c["opportunity_selected"] for c in r["counts"].values()], [1,1])

    def test_protected_guard_is_closed(self):
        rs = rows([0])
        self.assertTrue(protected(rs,H-timedelta(minutes=12,seconds=15)))
        self.assertTrue(protected(rs,H-timedelta(minutes=5)))
        self.assertFalse(protected(rs,H-timedelta(minutes=12,seconds=16)))
        self.assertFalse(protected(rs,H-timedelta(minutes=4,seconds=59)))

    def test_continuous_guard_exact(self):
        rs=rows([0])
        self.assertFalse(continuous_opportunity(rs,H-timedelta(minutes=12),H-timedelta(minutes=5)))
        self.assertTrue(continuous_opportunity(rs,H-timedelta(minutes=12,seconds=16),H-timedelta(minutes=5)))
        self.assertTrue(continuous_opportunity(rs,H-timedelta(minutes=12),H-timedelta(minutes=4,seconds=59)))
        self.assertFalse(continuous_opportunity(rs,H-timedelta(minutes=5),H-timedelta(minutes=5)))

    def test_late_schedule_distinct(self):
        r=replay(H-timedelta(minutes=26), rows([0]))
        self.assertEqual(r["counts"]["T30"], {"schedule_not_yet_observed":1})
        self.assertEqual(r["counts"]["T20"], {"opportunity_selected":1})

    def test_two_guard_intervals_fully_block_target(self):
        rs=rows([0,10,20])
        r=replay(H-timedelta(hours=1),rs)
        x=[v for v in r["details"] if v["raceID"]==rs[-1][1] and v["stage"]=="T30"][0]
        self.assertEqual(x["state"],"entire_available_window_protected")

    def test_replay_matches_original_collector_with_synthetic_fetch(self):
        rs=rows([0,10,15,30])
        races=[{"race_id":rid,"start_time":post.strftime("%H:%M"),"surface":"芝","race_name":"fixture"} for post,rid in rs]
        start=H-timedelta(minutes=33)
        end=H+timedelta(minutes=15)
        expected=replay(start,rs)
        actual={}
        with tempfile.TemporaryDirectory() as tmp:
            tick=start
            while tick<=end:
                f=collect_due(Path(tmp),DAY,races,clock=lambda:tick,
                              fetch=lambda rid,pool:b'{}', enabled=True)
                if f is not None:
                    item=json.loads(f.read_text())
                    c=item["claim"]
                    actual[(c["raceID"],c["stage"])]=tick.isoformat()
                tick+=timedelta(seconds=10)
        self.assertEqual(actual,{(x["raceID"],x["stage"]):x["selectedAtJST"] for x in expected["details"] if x["selectedAtJST"]})

    def test_saved_blob_verifies_and_tampering_fails(self):
        fixtures=json.loads((Path(__file__).parent/"fixtures/timed_schedule_replay_20261219.json").read_text())
        for f in fixtures:
            _,rs=schedule_from_fixture(f)
            self.assertTrue(rs)
        with self.assertRaises(ValueError):
            schedule_from_fixture({**fixtures[0],"raw":fixtures[0]["raw"]+" "})

    def test_full_replay_reconciles_every_expected_stage(self):
        fixtures=json.loads((Path(__file__).parent/"fixtures/timed_schedule_replay_20261219.json").read_text())
        r=audit(fixtures)
        count=sum(d["races"] for d in r["days"])
        self.assertEqual(count,221)
        for key in ("idealAggregate","observedStartAggregate"):
            for stage in STAGES:
                self.assertEqual(sum(r[key][stage].values()),count)
        self.assertEqual(sum(c["opportunity_selected"] for c in r["observedStartAggregate"].values()),178)


if __name__=="__main__":
    unittest.main()
