"""影像截圖輔助辨識：仲裁一致/衝突/缺失/降級 + 交接語 + pipeline 接線。"""
import unittest

from monitor.screen_tracker import ScreenTracker, arbitrate, detect_handover


class ArbitrateTest(unittest.TestCase):
    def test_agree(self):
        member, note = arbitrate("邱若華", "邱若華")
        self.assertEqual(member, "邱若華")
        self.assertIn("佐證一致", note)

    def test_conflict_flags_not_overwrite(self):
        member, note = arbitrate("許智傑", "邱若華")
        self.assertEqual(member, "許智傑")
        self.assertIn("【待核對】", note)
        self.assertIn("邱若華", note)
        self.assertIn("許智傑", note)

    def test_screen_fills_unknown(self):
        for voice in ("", "主席", "委員（未辨識）"):
            member, note = arbitrate(voice, "林俊憲")
            self.assertEqual(member, "林俊憲")
            self.assertIn("補位", note)

    def test_no_screen_unchanged(self):
        self.assertEqual(arbitrate("萬美玲", ""), ("萬美玲", ""))


class HandoverTest(unittest.TestCase):
    def test_handover_title(self):
        self.assertEqual(detect_handover("請副署長說明"), "副署長")

    def test_handover_official_roster(self):
        officials = ["林宜敬 部長", "黃雅萍 副署長"]
        self.assertEqual(
            detect_handover("這部分請副署長說明", officials),
            "黃雅萍 副署長")

    def test_no_handover(self):
        self.assertEqual(detect_handover("委員質詢預算"), "")


class TrackerTest(unittest.TestCase):
    def test_sampling_interval_and_smoothing(self):
        calls = []
        seq = iter(["邱若華", "邱若華", "許智傑", "邱若華"])

        def fake(video, t, roster):
            calls.append(t)
            return next(seq), ""

        tr = ScreenTracker("v.mp4", interval=3.0, identify_fn=fake)
        self.assertEqual(tr.sample(0), "邱若華")
        self.assertEqual(tr.sample(1), "邱若華")
        self.assertEqual(len(calls), 1)
        tr.sample(3)
        tr.sample(6)
        self.assertEqual(tr.sample(9), "邱若華")

    def test_ocr_failure_degrades(self):
        def boom(video, t, roster):
            raise RuntimeError("tesseract missing")
        tr = ScreenTracker("v.mp4", identify_fn=boom)
        self.assertEqual(tr.sample(0), "")

    def test_disabled(self):
        tr = ScreenTracker("v.mp4", identify_fn=lambda *a: ("邱若華", ""),
                           enabled=False)
        self.assertEqual(tr.sample(0), "")


class PipelineWiringTest(unittest.TestCase):
    def test_run_pipeline_uses_screen_tracker(self):
        import inspect
        from monitor import pipeline
        self.assertIn("screen_tracker",
                      inspect.signature(pipeline.run_pipeline).parameters)
        src = inspect.getsource(pipeline.run_pipeline)
        self.assertIn("screen_tracker.arbitrate_at", src)

    def test_cli_flags(self):
        from monitor.cli import build_parser
        args = build_parser().parse_args(["--file", "x.mp4"])
        self.assertTrue(args.screen_id)
        self.assertEqual(args.screen_interval, 3.0)
        args = build_parser().parse_args(
            ["--file", "x.mp4", "--no-screen-id"])
        self.assertFalse(args.screen_id)


def _tracker_by_time(fn):
    """fn(t)->name 的 mock tracker（每 3 秒一格）。"""
    return ScreenTracker("v.mp4", interval=3.0,
                         identify_fn=lambda v, t, r: (fn(t), ""))


def _feed(tr, start, end):
    t = start
    while t <= end:
        tr.sample(t)
        t += 3.0


class ConfirmTest(unittest.TestCase):
    """衝突連續截圖取證：1 分鐘持續一致依截圖修正。"""

    def test_sustained_60s_overrides_voice(self):
        tr = _tracker_by_time(lambda t: "邱若華")
        _feed(tr, 0, 57)
        member, note = tr.arbitrate_at(60, "許智傑")
        self.assertEqual(member, "邱若華")
        self.assertIn("畫面連續一致 60 秒，依截圖修正", note)
        self.assertIn("唱名許智傑→畫面邱若華", note)

    def test_short_consistency_flags_only(self):
        tr = _tracker_by_time(lambda t: "邱若華")
        _feed(tr, 0, 27)  # 只累積約 30 秒
        member, note = tr.arbitrate_at(30, "許智傑")
        self.assertEqual(member, "許智傑")
        self.assertIn("【待核對】", note)

    def test_ocr_misses_tolerated(self):
        # 每 5 格漏讀 1 格，成功讀取仍 ≥16 格且一致率 100%
        tr = _tracker_by_time(
            lambda t: "" if int(t // 3) % 5 == 4 else "邱若華")
        _feed(tr, 0, 57)
        member, note = tr.arbitrate_at(60, "許智傑")
        self.assertEqual(member, "邱若華")
        self.assertIn("依截圖修正", note)

    def test_too_many_misses_not_confirmed(self):
        tr = _tracker_by_time(
            lambda t: "邱若華" if int(t // 3) % 2 == 0 else "")
        _feed(tr, 0, 57)
        member, note = tr.arbitrate_at(60, "許智傑")
        self.assertEqual(member, "許智傑")
        self.assertIn("【待核對】", note)

    def test_change_after_confirm_expires(self):
        # 邱若華確認後換許智傑：新委員未滿 1 分鐘不得依截圖修正
        tr = _tracker_by_time(
            lambda t: "邱若華" if t < 63 else "許智傑")
        _feed(tr, 0, 60)
        self.assertEqual(tr.confirmed_name(60), "邱若華")
        _feed(tr, 63, 90)
        member, note = tr.arbitrate_at(90, "邱若華")
        self.assertEqual(member, "邱若華")
        self.assertIn("【待核對】", note)
        # 新委員再持續滿 1 分鐘後才可依截圖修正
        _feed(tr, 93, 120)
        member, note = tr.arbitrate_at(123, "邱若華")
        self.assertEqual(member, "許智傑")
        self.assertIn("依截圖修正", note)

    def test_mixed_names_not_confirmed(self):
        tr = _tracker_by_time(
            lambda t: "邱若華" if int(t // 3) % 4 else "許智傑")
        _feed(tr, 0, 57)
        self.assertEqual(tr.confirmed_name(60), "")


if __name__ == "__main__":
    unittest.main()
