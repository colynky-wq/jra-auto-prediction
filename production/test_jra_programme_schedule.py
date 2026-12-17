import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from jra_programme_schedule import (
    parse_programme, programme_url, require_current_entry, eligible_response, fetch_programme,
)


def programme(venues=(("5回中山2日", "09"), ("5回阪神2日", "10"), ("4回中京2日", "11"))):
    html = "<h1>2026年12月6日（日曜）　競馬番組</h1>"
    for title, hour in venues:
        html += f"<h2>{title}</h2><table><tr><th>レース番号</th><th>レース名・条件</th><th>発走時刻</th></tr>"
        for n in range(1, 13):
            name = "障害3歳以上未勝利" if n == 4 and hour == "09" else "2歳未勝利"
            html += f"<tr><th>{n}レース</th><td>{name} 1,800（ダ）</td><td>{int(hour)+(n-1)//2}時{30*((n-1)%2):02d}分</td></tr>"
        html += "</table>"
    return html


class ProgrammeTest(unittest.TestCase):
    def parse(self, html=None, date="20261206"):
        return parse_programme(programme() if html is None else html, date,
                               classify=lambda text: "未勝利")

    def test_three_meetings_and_race_ids(self):
        rows = self.parse()
        self.assertEqual(len(rows), 36)
        self.assertEqual({r["race_id"][:10] for r in rows},
                         {"2026060502", "2026090502", "2026070402"})
        self.assertEqual(sum(r["surface"] == "障" for r in rows), 1)
        self.assertTrue(all(r["_schedule_source"] == "jra_programme_provisional" for r in rows))

    def test_wrong_date(self):
        with self.assertRaises(ValueError):
            self.parse(date="20261207")

    def test_incomplete_and_duplicate_meeting(self):
        with self.assertRaises(ValueError):
            self.parse(programme().replace("12レース", "13レース", 1))
        with self.assertRaises(ValueError):
            self.parse(programme().replace("5回阪神2日", "5回中山2日"))

    def test_post_and_course_are_required(self):
        for html in (programme().replace("9時00分", "未定", 1),
                     programme().replace("1,800（ダ）", "未定", 1)):
            with self.assertRaises(ValueError):
                self.parse(html)

    def test_programme_url(self):
        self.assertEqual(programme_url("20261206"),
                         "https://www.jra.go.jp/keiba/calendar2026/2026/12/1206.html")

    def test_explicit_denial_does_not_trigger_fallback(self):
        for status, body in [(403,b""),(429,b""),(401,b""),(400,b"Access denied")]:
            self.assertFalse(eligible_response(SimpleNamespace(status_code=status, content=body)))
        self.assertTrue(eligible_response(SimpleNamespace(status_code=400, content=b"")))
        self.assertTrue(eligible_response(SimpleNamespace(status_code=503, content=b"")))

    def test_official_denial_no_retry(self):
        session = Mock()
        session.get.return_value = SimpleNamespace(status_code=403, content=b"")
        with self.assertRaisesRegex(RuntimeError, "403"):
            fetch_programme(session, "20261206", classify=lambda _: "未勝利")
        session.get.assert_called_once()

    def test_current_entry_confirmation(self):
        row = self.parse()[0]
        evidence = {"raceID":row["race_id"],"raceDate":"2026-12-06",
                    "scheduledPostJST":"2026-12-06T09:00:00+09:00",
                    "capturedAtJST":"2026-12-06T08:50:00+09:00",
                    "sourceSHA256":"a"*64,"surface":"ダ","distanceM":1800,"raceClass":"未勝利"}
        require_current_entry(row, "20261206", evidence)
        for key, value in [("scheduledPostJST","2026-12-06T09:05:00+09:00"),
                           ("raceID","202609050201"),("raceDate","2026-12-05"),
                           ("distanceM",1600),("surface","芝"),("raceClass",None),
                           ("capturedAtJST","2026-12-05T08:50:00+09:00"),
                           ("sourceSHA256","")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                require_current_entry(row, "20261206", dict(evidence, **{key:value}))
        with self.assertRaises(ValueError):
            require_current_entry(row, "20261206", None)
        require_current_entry({"race_id":row["race_id"]}, "20261206", None)


if __name__ == "__main__":
    unittest.main()
