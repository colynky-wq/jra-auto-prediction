import json
from datetime import datetime, timedelta
from itertools import combinations
from types import SimpleNamespace
from unittest import TestCase, mock
from tempfile import TemporaryDirectory
from pathlib import Path

import pandas as pd

from decision_capture_v2 import capture, due
from decision_v2 import check_time, forecast


class TestDecision(TestCase):
    def setUp(self):
        self.now = datetime.fromisoformat("2026-12-20T10:00:00+09:00")
        self.post = self.now + timedelta(minutes=25)
        self.win = dict(sourceRaceID="202606050602", sourceRaceDateJST="20261220",
                        sourceProvider="jra_official_web", receivedAtJST=self.now.isoformat(),
                        sourceUpdatedAtJST=(self.now-timedelta(seconds=120)).isoformat())
        self.horses = [dict(number=i, odds=i+1, aiProbability=1/(i+1)) for i in range(1, 8)]
        self.pairs = [dict(number1=a, number2=b, oddsLow=20, oddsHigh=25)
                      for a,b in combinations(range(1,8), 2)]
        self.wide = dict(freshnessEvidence=self.win.copy(), status="verified_interim",
                         raceID="202606050602", scheduledPostJST=self.post.isoformat(), pairs=self.pairs)

    def status(self):
        return check_time("202606050602", "20261220", self.post, self.now, self.win, self.wide)

    def test_cutoff(self):
        self.assertEqual(self.status(), "verified")
        self.now += timedelta(microseconds=1)
        self.assertEqual(self.status(), "stale_or_future")

    def test_source(self):
        self.win["sourceUpdatedAtJST"] = self.now.isoformat()
        self.assertEqual(self.status(), "different_update")
        self.win["sourceProvider"] = "other"
        self.assertEqual(self.status(), "source_mismatch")

    def test_future(self):
        self.win["sourceUpdatedAtJST"] = (self.now+timedelta(seconds=1)).isoformat()
        self.assertEqual(self.status(), "stale_or_future")

    def test_joint(self):
        a = forecast(self.horses, self.pairs)["ai"]
        for rank in range(3):
            self.assertAlmostEqual(sum(x[rank] for x in a["top"].values()), rank+1)
        self.assertAlmostEqual(sum(a["wide"].values()), 3)
        self.assertAlmostEqual(sum(a["quotedRisk"].values()), 1)
        self.assertAlmostEqual(sum(a["favoriteOutAndTop3"].values()), 3*(1-a["top"][1][2]))
        self.assertEqual(a["favoriteOutAndTop3"][1], 0)
        self.assertAlmostEqual(a["favoriteOutAndTop3"][2], a["top"][2][2]-a["wide"]["0102"])

    def test_incomplete(self):
        for pairs in (self.pairs[:-1], self.pairs+self.pairs[:1]):
            with self.assertRaises(ValueError):
                forecast(self.horses, pairs)

    def test_capture(self):
        with TemporaryDirectory() as root:
            base = SimpleNamespace(TARGET_DATE8="20261220", HERE=Path(root)/"production",
                                   race_post_datetime=lambda d,t: self.post if t=="10:25" else self.now,
                                   JST=self.now.tzinfo, now_jst=lambda: self.now,
                                   fetch_jra_entry_table=lambda *a, **kw: ({"馬番":range(1,8)}, None, "url"))
            race = dict(race_id="202606050602", surface="芝", distance=1600, start_time="10:25")
            deadline = self.post
            self.assertEqual(due(base, [race], set(), deadline), race)
            self.assertIsNone(due(base, [race, dict(race,start_time="10:00")], set(), deadline))
            def fetch(*args, **kw):
                kw["win_observer"]("html", self.now)
                return self.wide
            output = pd.DataFrame([{"馬番":i,"馬名":str(i),"単勝オッズ":i+1,"AI勝率(%)":100/(i+1)}
                                   for i in range(1,8)])
            topk = SimpleNamespace(predict_observation=lambda *args: output)
            with mock.patch("decision_capture_v2.fetch_jra_wide_odds", side_effect=fetch) as request, \
                    mock.patch("decision_capture_v2.parse_jra_win_odds",
                               return_value=({"馬番":range(1,8)}, {"preflightFreshnessEvidence":self.win})):
                capture(base, topk, race, None, None)
                capture(base, topk, race, None, None)
                request.assert_called_once()
            r = json.loads(next(Path(root).rglob("*.json")).read_text())
            self.assertEqual(r["action"], "hold")
            self.assertEqual(r["status"], "verified")
            self.assertEqual(len(r["ai"]["wide"]), 21)
