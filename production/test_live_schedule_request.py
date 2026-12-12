import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from live_schedule_request import request_race_list, RACE_LIST_URL


def response(code, content=b""):
    return SimpleNamespace(status_code=code, content=content, url=RACE_LIST_URL)


class ScheduleRequestTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.sleep = Mock()

    def request(self, recover=True):
        return request_race_list(self.session, "20261206",
                                 recover_empty_400=recover, sleep=self.sleep)

    def test_first_success_no_wait(self):
        good = response(200, b"schedule")
        self.session.get.return_value = good
        self.assertIs(self.request(), good)
        self.sleep.assert_not_called()
        self.session.get.assert_called_once_with(
            RACE_LIST_URL, params={"kaisai_date": "20261206"}, timeout=30)

    def test_empty_400_then_success(self):
        good = response(200, b"schedule")
        self.session.get.side_effect = [response(400), good]
        self.assertIs(self.request(), good)
        self.sleep.assert_called_once_with(30)
        self.assertEqual(self.session.get.call_count, 2)
        self.assertEqual(self.session.get.call_args_list[0],
                         self.session.get.call_args_list[1])

    def test_persistent_empty_400_is_bounded(self):
        bad = response(400)
        self.session.get.return_value = bad
        self.assertIs(self.request(), bad)
        self.assertEqual(self.session.get.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [call(30), call(120)])

    def test_denials_and_nonempty_400_are_terminal(self):
        for code, body in [(401, b""), (403, b""), (429, b""),
                           (400, b"Access denied"), (400, b"Bad request")]:
            with self.subTest(code=code, body=body):
                self.session.reset_mock()
                self.sleep.reset_mock()
                bad = response(code, body)
                self.session.get.return_value = bad
                self.assertIs(self.request(), bad)
                self.assertEqual(self.session.get.call_count, 1)
                self.sleep.assert_not_called()

    def test_nonlive_does_not_retry(self):
        bad = response(400)
        self.session.get.return_value = bad
        self.assertIs(self.request(False), bad)
        self.assertEqual(self.session.get.call_count, 1)
        self.sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
