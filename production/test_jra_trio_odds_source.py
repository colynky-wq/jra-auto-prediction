"""Synthetic schema and fail-closed tests; not evidence of live JRA trio access."""
from datetime import timedelta
from itertools import combinations
from pathlib import Path
import tempfile
import unittest

from jra_trio_odds_source import JRATrioOddsError, parse_trio_page, fetch_jra_trio_odds, save_research
from jra_wide_odds_source import JRAAccessRestricted, JRAWinOddsError, ACCESS_O
from test_jra_wide_odds_source import RACE, DATE, URL, RECEIPT, LABEL, header, action
from win_odds_freshness import WinOddsFreshnessError


def page(update="9時59分現在オッズ", label=LABEL, rows=None):
    if rows is None:
        rows = [(a,b,c,"62.7") for a,b,c in combinations([1,3,5,7],3)]
    tables = []
    for a,b in sorted({(a,b) for a,b,c,p in rows}):
        body = "".join(f'<tr><th scope="row">{c}</th><td><strong>{p}</strong></td></tr>'
                       for aa,bb,c,p in rows if (aa,bb)==(a,b))
        tables.append(f'<table class="basic narrow-xy fuku3"><caption>{a}-{b}</caption><tbody>{body}</tbody></table>')
    return (header("3連複オッズ（馬番順）",label)
            + '<div class="date_line"><div class="cell time">発走時刻：<strong>10時15分</strong></div></div>'
            + f'<div class="refresh_line"><div class="cell time"><strong>{update}</strong></div></div>'
            + "".join(tables))


class TrioTests(unittest.TestCase):
    def parse(self, html=None, receipt=RECEIPT, **kw):
        return parse_trio_page(html or page(), RACE, DATE, [1,3,5,7], receipt, **kw)

    def test_coverage_and_clocks(self):
        snap = self.parse()
        self.assertEqual(snap["tripleCount"], 4)
        self.assertEqual(snap["triples"][0], {"numbers":[1,3,5],"odds":62.7})
        self.assertEqual(snap["freshnessEvidence"]["sourceAgeSecondsAtReceipt"],360)

    def test_invalid_coverage_duplicate_price_and_identity(self):
        for rows in ([(1,3,5,"62.7")], [(1,3,5,"62.7")]*2,
                     [(1,3,5,"-")], [(1,3,5,"0.5")]):
            with self.assertRaises(JRATrioOddsError):
                self.parse(page(rows=rows))
        with self.assertRaises(JRAWinOddsError):
            self.parse(page(label=LABEL.replace("2レース","3レース")))

    def test_stale_future_and_late(self):
        for label in ("9時34分現在オッズ","10時06分現在オッズ"):
            with self.assertRaises(WinOddsFreshnessError):
                self.parse(page(label))
        with self.assertRaises(JRATrioOddsError):
            self.parse(receipt=RECEIPT+timedelta(minutes=3))

    def test_final_is_diagnostic_only(self):
        with self.assertRaises(JRATrioOddsError):
            self.parse(page("最終オッズ"))
        snap = self.parse(page("最終オッズ"), inspect_final=True)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(JRATrioOddsError):
                save_research(tmp,snap,clock=lambda:RECEIPT)
            self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_separate_first_write_and_expiry(self):
        snap = self.parse()
        with tempfile.TemporaryDirectory() as tmp:
            path = save_research(tmp,snap,clock=lambda:RECEIPT)
            self.assertEqual(path.parent.name,"jra_trio_research")
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                save_research(tmp,snap,clock=lambda:RECEIPT+timedelta(seconds=1))
            self.assertEqual(path.read_bytes(),before)
            with self.assertRaises(JRATrioOddsError):
                save_research(tmp,snap,clock=lambda:RECEIPT+timedelta(minutes=3))

    def test_navigation_and_access_restriction(self):
        entry = header("出馬表") + f'<li class="odds">{action("race-token/11","オッズ")}</li>'
        entry += "<table>"+"".join(f'<tr><td class="num">{n}</td><td class="horse">Horse</td></tr>' for n in (1,3,5,7))+"</table>"
        win = header("単勝・複勝オッズ（馬番順）")+f'<ul class="nav pills"><li>{action("trio-token/21","3連複")}</li></ul>'
        class Response:
            apparent_encoding = "Windows-1252"
            def __init__(self,html,status=200):
                self.content = ('<meta charset="Shift_JIS">'+html).encode("cp932")
                self.status_code = status
        class Session:
            def __init__(self,status=200):
                self.status=status
                self.headers={}
                self.calls=[]
            def get(self,url,**kw):
                self.calls.append(url)
                return Response(entry,self.status)
            def post(self,url,**kw):
                token=kw["data"]["cname"]
                self.calls.append(token)
                return Response(win if token=="race-token/11" else page())
        session=Session()
        snap=fetch_jra_trio_odds(RACE,DATE,entry_url=URL,session=session,clock=lambda:RECEIPT)
        self.assertEqual(snap["tripleCount"],4)
        self.assertEqual(session.calls,[URL,"race-token/11","trio-token/21"])
        denied=Session(429)
        with self.assertRaises(JRAAccessRestricted):
            fetch_jra_trio_odds(RACE,DATE,entry_url=URL,session=denied,clock=lambda:RECEIPT)
        self.assertEqual(denied.calls,[URL])


if __name__=="__main__":
    unittest.main()
