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
        self.wide = dict(freshnessEvidence=self.win.copy(), status="verified_early_interim",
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

    def test_one_day_early_capture_pause(self):
        race = dict(race_id="202606050602", start_time="10:25")
        base = SimpleNamespace(TARGET_DATE8="20261227", HERE=Path(self.enterContext(TemporaryDirectory()))/"production", now_jst=lambda: self.now,
                               race_post_datetime=lambda d, t: self.post)
        self.assertIsNone(due(base, [race], set(), self.post))
        for day in ("20261226", "20261228", "20270104"):
            with self.subTest(day=day):
                base.TARGET_DATE8 = day
                self.assertEqual(due(base, [race], set(), self.post), race)

    def test_capture(self):
        with TemporaryDirectory() as root:
            frame = pd.DataFrame({"馬番":range(1,8)})
            frame.attrs["entryHTML"] = "entry"
            base = SimpleNamespace(TARGET_DATE8="20261220", HERE=Path(root)/"production",
                                   race_post_datetime=lambda d,t: self.post if t=="10:25" else self.now,
                                   JST=self.now.tzinfo, now_jst=lambda: self.now,
                                   fetch_jra_entry_table=lambda *a, **kw: (frame, None, "url"))
            race = dict(race_id="202606050602", surface="芝", distance=1600, start_time="10:25")
            deadline = self.post
            self.assertEqual(due(base, [race], set(), deadline), race)
            self.assertIsNone(due(base, [race, dict(race,start_time="10:00")], set(), deadline))
            def fetch(*args, **kw):
                self.assertEqual(kw["entry_html"], "entry")
                self.assertTrue(kw["early_research"])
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

    def test_review(self):
        from decision_review_v2 import review, key
        from decision_v2 import challenger
        schedule = dict(raceID=self.wide["raceID"], raceDate="2026-12-20",
                        scheduledPostJST=self.post.isoformat())
        record = dict(day="20261220",raceID=schedule["raceID"],scheduledPost=self.post.isoformat(),
                      recordedAt=self.now.isoformat(),version=2,researchOnly=True,action="hold",
                      status="verified",horses=self.horses,officialWide=self.wide,win=self.win,
                      **forecast(self.horses,self.pairs))
        record["half"] = challenger(record["ai"],self.pairs)
        record = json.loads(json.dumps(record))
        self.assertAlmostEqual(sum(record["half"]["wide"].values()), 3)
        finish = dict(schedule,horses=[dict(number=n,finishPosition=n) for n in range(1,8)])
        wide = dict(schedule,pairs=[dict(number1=a,number2=b,hit=True,payoutPer100Yen=200)
                                    for a,b in combinations(range(1,4),2)])
        self.assertEqual(review(schedule,record,None,None)["status"],"pending")
        settled = review(schedule,record,finish,wide)
        self.assertEqual(settled["status"],"settled")
        self.assertEqual(settled["ai"]["payout"],200*settled["ai"]["hits"])
        self.assertEqual(settled["winningWide"][key(2,1)],200)
        self.assertIn("half",settled)
        with self.assertRaisesRegex(ValueError,"payout_mismatch"):
            review(schedule,record,finish,dict(wide,pairs=wide["pairs"][:-1]))
        with self.assertRaisesRegex(ValueError,"field_changed"):
            review(schedule,record,dict(finish,horses=finish["horses"][:-1]),wide)
        with self.assertRaisesRegex(ValueError,"wrong_result"):
            review(schedule,record,dict(finish,raceID="other"),wide)
        with self.assertRaisesRegex(ValueError,"irregular_finish"):
            review(schedule,record,dict(finish,horses=finish["horses"][:3]+
                   [dict(number=4,finishPosition=3)]+finish["horses"][4:]),wide)
        record["ai"]["virtualWide"].append("0612")
        with self.assertRaisesRegex(ValueError,"forecast_mismatch"):
            review(schedule,record,finish,wide)

    def test_no_capture_counts_as_missing(self):
        from decision_review_v2 import build
        with TemporaryDirectory() as root:
            path = Path(root)/"20261220"
            path.mkdir()
            races = [dict(raceID="202606050602",raceDate="2026-12-20")]
            (path/"PaceRecordingSchedule.json").write_text(json.dumps(dict(races=races)))
            result = build(path)
            self.assertEqual(result["counts"],{"no_record":1})
            self.assertIsNone(result["totals"]["ai"]["wideBrier"])
            self.assertEqual(result["totals"]["ai"]["evaluated"],0)
