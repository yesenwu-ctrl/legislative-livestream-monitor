"""IVOD 發言名單介面測試（mock /Live/Status 回應，直播限定）。"""
import unittest

from monitor.ivod_speech import (IvodSpeechClient, arbitrate_priority,
                                 make_ivod_client_from_page,
                                 parse_set_status_parm,
                                 parse_status_response)

SAMPLE = {
    "speech": [
        {"order_": "0001", "ch_nam": "萬美玲", "stausa": "2"},
        {"order_": "0002", "ch_nam": "洪孟楷", "stausa": "3"},
        {"order_": "0003", "ch_nam": "陳清龍", "stausa": "1"},
        {"order_": "0004", "ch_nam": "游顥", "stausa": "0"},
    ],
    "menu": [{"meetid": "22155", "status": "質詢(10：30截止登記)",
              "speech_time": "4", "extend_time": "2",
              "guest_speech_time": "3", "guest_extend_time": "1"}],
}


class ParseTest(unittest.TestCase):
    def test_parse_speaking_and_status(self):
        sl = parse_status_response(SAMPLE, meetid="22155")
        self.assertEqual(sl.speaking, "洪孟楷")
        self.assertEqual(sl.next_up, "陳清龍")
        self.assertIn("質詢", sl.meet_status)
        self.assertEqual(sl.speech_time, "4")

    def test_parse_set_status_parm(self):
        html = ('<meta name="csrf-token" content="tok123" />'
                'setStatusParm("9", "8","22155","16_9","B")')
        p = parse_set_status_parm(html)
        self.assertEqual(p["comtid"], "9")
        self.assertEqual(p["meetid"], "22155")
        self.assertEqual(p["mettyp"], "B")


class ClientTest(unittest.TestCase):
    def test_poll_history_and_boundary(self):
        seq = iter([
            {"speech": [{"order_": "1", "ch_nam": "萬美玲",
                         "stausa": "3"}], "menu": []},
            {"speech": [{"order_": "2", "ch_nam": "洪孟楷",
                         "stausa": "3"}], "menu": []},
        ])
        client = IvodSpeechClient(params={"meetid": "1"},
                                  fetch_fn=lambda p: next(seq))
        client.poll(0)
        client.poll(300)
        self.assertEqual(client.speaking_at(100), "萬美玲")
        self.assertEqual(client.speaking_at(400), "洪孟楷")
        self.assertTrue(client.boundary_near(330))
        self.assertFalse(client.boundary_near(500))

    def test_poll_failure_keeps_latest(self):
        def boom(p):
            raise RuntimeError("net down")
        client = IvodSpeechClient(fetch_fn=boom)
        self.assertIsNone(client.poll(0))


class WiringTest(unittest.TestCase):
    def test_make_client_from_live_page(self):
        html = ('<meta name="csrf-token" content="tok123" />'
                'setStatusParm("9", "8","22155","16_9","B")')
        client = make_ivod_client_from_page(
            "https://ivod.ly.gov.tw/Live/Single/9/22155/live/09:00",
            poll_interval=30, fetch_html_fn=lambda url: html)
        self.assertIsNotNone(client)
        self.assertEqual(client.params["meetid"], "22155")
        self.assertEqual(client.params["csrf_token"], "tok123")
        self.assertEqual(client.poll_interval, 30)

    def test_make_client_degrades_when_page_has_no_params(self):
        client = make_ivod_client_from_page(
            "https://example.invalid", fetch_html_fn=lambda url: "<html/>")
        self.assertIsNone(client)

    def test_cli_parser_has_ivod_page(self):
        from monitor.cli import build_parser
        args = build_parser().parse_args(
            ["--file", "a.m4a", "--ivod-page",
             "https://ivod.ly.gov.tw/Live/Single/9/22155/live/09:00"])
        self.assertIn("ivod.ly.gov.tw", args.ivod_page)
        self.assertEqual(args.ivod_poll_seconds, 60.0)


class PriorityTest(unittest.TestCase):
    def test_ivod_wins_over_voice(self):
        member, note = arbitrate_priority("邱若華", "", "許智傑")
        self.assertEqual(member, "邱若華")
        self.assertIn("IVOD發言名單修正", note)

    def test_strip_wins_when_no_ivod(self):
        member, _ = arbitrate_priority("", "邱若華", "許智傑")
        self.assertEqual(member, "邱若華")

    def test_boundary_ivod_not_alone(self):
        member, note = arbitrate_priority("洪孟楷", "", "萬美玲",
                                          boundary=True)
        self.assertEqual(member, "萬美玲")
        self.assertIn("待核對", note)

    def test_voice_fallback(self):
        member, note = arbitrate_priority("", "", "洪孟楷")
        self.assertEqual((member, note), ("洪孟楷", ""))

    def test_ivod_and_strip_conflict_pending_no_hard_label(self):
        member, note = arbitrate_priority("邱若華", "許智傑", "許智傑")
        self.assertEqual(member, "")
        self.assertIn("待核對", note)
        self.assertIn("姓名條", note)
        self.assertIn("IVOD", note)


if __name__ == "__main__":
    unittest.main()
