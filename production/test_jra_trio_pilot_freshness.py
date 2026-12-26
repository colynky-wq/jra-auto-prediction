import json
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from jra_trio_pilot import capture
from odds_freshness_research import classify, report
from test_jra_trio_odds_source import TrioTests, RECEIPT, RACE, DATE, URL


class PilotAndFreshnessTests(unittest.TestCase):
    def race(self):
        return {"raceDate":"2026-11-23","raceID":RACE,"startTime":"10:15",
                "captureQuality":"formal_10min","predictionTiming":"live_10min",
                "horses":[{"number":n} for n in [1,3,5,7]]}

    def test_one_attempt_and_independent_archive(self):
        calls=[]
        def fetch(*args,**kwargs):
            calls.append(args)
            return TrioTests().parse()
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT,fetch=fetch),"verifiedSaved")
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT,fetch=fetch),"alreadyAttempted")
            self.assertEqual(len(calls),1)
            d=report(tmp,DATE)
            self.assertEqual(d["counts"],[{"provider":"jra_official_web","betType":"trio","status":"fresh","count":1}])
            self.assertFalse((Path(tmp)/"reports"/DATE/"portfolio_live10").exists())

    def test_failure_stays_research_only_and_no_retry(self):
        calls=[]
        def fetch(*args,**kwargs):
            calls.append(args)
            raise ValueError("network")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT,fetch=fetch),"fetchFailed")
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT,fetch=fetch),"alreadyAttempted")
            self.assertEqual(len(calls),1)
            self.assertEqual(report(tmp,DATE)["rows"],[])
            self.assertFalse((Path(tmp)/"reports"/DATE/"jra_trio_research").exists())

    def test_official_restriction_marker_blocks_trio_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker=Path(tmp)/"reports"/DATE/"JRAWinOddsFallbackAccessRestricted.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("{}")
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT,
                                     fetch=lambda *a,**k:self.fail("must not fetch")),"officialAccessRestricted")
            self.assertFalse((marker.parent/"JRATrioPilotAttempt.json").exists())

    def test_durable_refusal_and_new_refusal_stop_optional_fetch(self):
        from capture_integrity_runtime import record_jra_refusal, jra_optional_refusal_recorded
        from jra_win_odds_source import JRAAccessRestricted
        with tempfile.TemporaryDirectory() as tmp:
            record_jra_refusal(tmp, DATE, RACE, [RACE], RECEIPT, "jra_entry_access_restricted_http_403")
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT,
                                     fetch=lambda *a,**k:self.fail("must not fetch")), "officialAccessRestricted")
        with tempfile.TemporaryDirectory() as tmp:
            def rejected(*a, **k):
                raise JRAAccessRestricted("jra_trio_odds_access_restricted_http_403")
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT,fetch=rejected), "fetchFailed")
            self.assertTrue(jra_optional_refusal_recorded(tmp, DATE))
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT,
                                     fetch=lambda *a,**k:self.fail("must not fetch")), "officialAccessRestricted")

    def test_expired_never_fetches(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(capture(tmp,self.race(),URL,clock=lambda:RECEIPT+timedelta(minutes=3),
                                     fetch=lambda *a,**k:self.fail("must not fetch")),"notEligible")

    def test_unknown_stale_fresh_future(self):
        for source,status in [(None,"unknown"),("2026-11-23 09:34:59","stale"),
                              ("2026-11-23 09:35:00","fresh"),("2026-11-23 10:06:00","future_timestamp")]:
            self.assertEqual(classify(source,RECEIPT.isoformat())["status"],status)

    def test_netkeiba_and_jra_separate_readonly(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"reports"/DATE/"all_bet_v1"/"win"/(RACE+".json")
            p.parent.mkdir(parents=True)
            d={"prediction":{"raceID":RACE,"winOddsFreshness":{"sourceProvider":"jra_official_web",
                "sourceUpdatedAtJST":"2026-11-23 10:04:00","receivedAtJST":RECEIPT.isoformat()}},
                "officialDatetime":"2026-11-23 09:12:00","receivedAtJST":RECEIPT.isoformat()}
            p.write_text(json.dumps(d))
            before=p.read_bytes()
            rows=report(tmp,DATE)["rows"]
            self.assertEqual([(r["provider"],r["status"]) for r in rows],[("netkeiba_api","stale"),("jra_official_web","fresh")])
            self.assertEqual(p.read_bytes(),before)


if __name__=="__main__":
    unittest.main()
