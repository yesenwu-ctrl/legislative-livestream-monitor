"""v14 姓名條影像新模式測試（mock OCR 訊號，不需影片/tesseract）。"""
import unittest

from monitor.name_strip import (NameStripTracker, StripSignal, WallAligner,
                                choose_speaker, clean_strip_text,
                                fuzzy_match_name, mouth_arbitrate,
                                parse_wall_clock)

LEGISLATORS = ["洪孟楷", "萬美玲", "邱若華", "林俊憲", "許智傑"]
OFFICIALS = ["林宜敬", "黃雅萍"]


def feed(tracker, left, right, t0=0, n=21, wall0=36000.0):
    for i in range(n):
        t = t0 + i * 3
        tracker.sample(t)
    return tracker


def make(left="洪孟楷", right="林宜敬", wall=True):
    def fn(t):
        return StripSignal(t=t, left=left, right=right,
                           wall=(36000.0 + t) if wall else None)
    return NameStripTracker(legislators=LEGISLATORS, officials=OFFICIALS,
                            sample_fn=fn)


class CleanFuzzyTest(unittest.TestCase):
    def test_clean_strips_title_and_party(self):
        self.assertEqual(clean_strip_text("立法委員洪孟楷（國）"), "洪孟楷")
        self.assertEqual(clean_strip_text("數發部長林宜敬"), "林宜敬")

    def test_fuzzy_partial_ocr(self):
        # 直式姓名條 OCR 殘字（實測只讀出部分字）
        self.assertEqual(fuzzy_match_name("孟楷", LEGISLATORS), "洪孟楷")
        self.assertEqual(fuzzy_match_name("立法委員洪孟楷（國）",
                                          LEGISLATORS), "洪孟楷")
        self.assertEqual(fuzzy_match_name("林", OFFICIALS), "林宜敬")

class OcrEngineTest(unittest.TestCase):
    def test_vertical_strips_use_chi_tra_vert_wall_uses_chi_tra(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from PIL import Image
        from monitor.name_strip import ocr_strip_frame
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "frame.png"
            Image.new("RGB", (1920, 1080), (0, 0, 0)).save(p)
            calls = []

            def fake_ocr(img_path, lang="chi_tra", psm=7):
                calls.append((lang, psm))
                if len(calls) <= 2:
                    return "王美惠"
                return "11-18-115 09:46:55"

            with patch("monitor.screen_id._ocr", side_effect=fake_ocr):
                sig = ocr_strip_frame(p, LEGISLATORS, OFFICIALS)
        self.assertEqual(calls, [("chi_tra_vert", 5), ("chi_tra_vert", 5),
                                 ("eng", 7)])
        self.assertEqual(sig.wall, 9 * 3600 + 46 * 60 + 55)

    def test_fuzzy_no_match(self):
        self.assertEqual(fuzzy_match_name("蜀去閃", LEGISLATORS), "")
        self.assertEqual(fuzzy_match_name("", LEGISLATORS), "")


class WallClockTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_wall_clock("11-18-115 09:46:55"),
                         9 * 3600 + 46 * 60 + 55)
        self.assertEqual(parse_wall_clock("09:32:23"),
                         9 * 3600 + 32 * 60 + 23)
        # OCR 常把冒號認成分號/全形冒號
        self.assertEqual(parse_wall_clock("12-09-115 09;07:45"),
                         9 * 3600 + 7 * 60 + 45)
        self.assertEqual(parse_wall_clock("12-09-115 09：07：45"),
                         9 * 3600 + 7 * 60 + 45)
        self.assertIsNone(parse_wall_clock("交通委員會"))
        self.assertIsNone(parse_wall_clock("25:99:99"))

    def test_aligner_offset_and_degrade(self):
        a = WallAligner()
        self.assertTrue(a.degraded(0))
        # IVOD 時間比 YT 快 1248 秒（剪輯起點差），牆鐘相同
        a.add(yt_t=100.0, yt_wall=36000.0, ivod_t=1348.0,
              ivod_wall=36000.0)
        self.assertFalse(a.degraded(100.0))
        self.assertEqual(a.offset, 1248.0)
        self.assertEqual(a.to_ivod(100.0), 1348.0)
        self.assertEqual(a.to_yt(1348.0), 100.0)
        # 牆鐘漏讀 >2 分鐘降級
        self.assertTrue(a.degraded(100.0 + 121))


class PairLockTest(unittest.TestCase):
    def test_confirmed_pair_and_correction(self):
        tr = feed(make(), "洪孟楷", "林宜敬")
        q, r, conf_q, conf_r = tr.pair_at(60)
        self.assertEqual((q, r), ("洪孟楷", "林宜敬"))
        self.assertEqual((conf_q, conf_r), ("洪孟楷", "林宜敬"))
        # 唱名誤標許智傑，60 秒持續一致依截圖修正
        tr.aligner.add(0, 36000.0, 0, 36000.0)
        member, note = tr.arbitrate_at(60, "許智傑")
        self.assertEqual(member, "洪孟楷")
        self.assertIn("依截圖修正", note)
        self.assertIn("姓名條備詢者：林宜敬", note)

    def test_short_signal_only_flags(self):
        tr = feed(make(), "邱若華", "林宜敬", n=5)  # 只 12 秒
        tr.aligner.add(0, 36000.0, 0, 36000.0)
        member, note = tr.arbitrate_at(12, "許智傑")
        self.assertEqual(member, "許智傑")
        self.assertIn("待核對", note)

    def test_boundary_guard(self):
        seq = ["萬美玲"] * 21 + ["洪孟楷"] * 5
        calls = iter(seq)

        def fn(t):
            return StripSignal(t=t, left=next(calls, "洪孟楷"),
                               right="林宜敬", wall=36000.0 + t)
        tr = NameStripTracker(legislators=LEGISLATORS,
                              officials=OFFICIALS, sample_fn=fn)
        for i in range(26):
            tr.sample(i * 3)
        tr.aligner.add(0, 36000.0, 0, 36000.0)
        # 交界在 t=63，±30 秒保護帶內不修正
        self.assertTrue(tr.boundary_near(63))
        member, note = tr.arbitrate_at(66, "萬美玲")
        self.assertEqual(member, "萬美玲")
        self.assertIn("保護帶", note)

    def test_wall_degraded_round_only(self):
        tr = feed(make(wall=False), "洪孟楷", "林宜敬")
        member, note = tr.arbitrate_at(60, "許智傑")
        self.assertEqual(member, "許智傑")  # 未對齊不逐段修正
        self.assertIn("整輪佐證", note)

    def test_audio_time_queries_convert_video_offset(self):
        # offset=+1000（音訊 = 影像 + 1000）：正確音訊 t=2500 對應影像
        # t=1500（洪孟楷）；舊寫法直接拿 t=2500 會讀到未來 2440–2500 的
        # 陳素月（未來 15–16 分鐘的姓名條），不得再發生。
        names = {}
        for i in range(21):
            names[1440 + i * 3] = "洪孟楷"
            names[2440 + i * 3] = "陳素月"

        def fn(t):
            return StripSignal(t=t, left=names.get(t, ""),
                               right="林宜敬", wall=36000.0 + t)

        tr = NameStripTracker(legislators=LEGISLATORS, officials=OFFICIALS,
                              interval=3.0, sample_fn=fn)
        for t in sorted(names):
            tr.sample(float(t))
        tr.aligner.add(1440.0, 36000.0 + 1440.0, 2440.0,
                       36000.0 + 1440.0)
        self.assertEqual(tr.aligner.offset, 1000.0)
        self.assertEqual(tr.pair_at(2500.0), ("洪孟楷", "林宜敬",
                                             "洪孟楷", "林宜敬"))
        self.assertEqual(tr.name_count(2500.0, "洪孟楷"), 20)
        self.assertEqual(tr.name_count(2500.0, "陳素月"), 0)
        self.assertTrue(tr.boundary_near(3440.0))
        member, note = tr.arbitrate_at(2500.0, "許智傑")
        self.assertEqual(member, "洪孟楷")
        self.assertIn("依截圖修正", note)
        from monitor.committee import IdentityLock
        member, _note, ev = IdentityLock(roster=None, strip=tr).resolve(
            2500.0, "洪孟楷")
        self.assertEqual(member, "洪孟楷")
        self.assertEqual(ev["strip_confirmed"], "洪孟楷")


class AdvanceSamplingTest(unittest.TestCase):
    def test_advance_to_samples_every_interval_in_media_time(self):
        calls = []

        def fn(t):
            calls.append(t)
            return StripSignal(t=t, left="洪孟楷", right="林宜敬",
                               wall=36000.0 + t)

        tr = NameStripTracker(legislators=LEGISLATORS, officials=OFFICIALS,
                              interval=3.0, sample_fn=fn, screen_offset=0.0)
        for i in range(1, 61):
            tr.advance_to(float(i))
        # 每 3 秒一格：1,4,7,...58 共 20 格 → 60 秒窗內可達 16 格門檻
        self.assertGreaterEqual(len(calls), 19)
        self.assertLessEqual(len(calls), 21)
        self.assertFalse(tr.aligner.degraded(60))
        member, note = tr.arbitrate_at(60, "許智傑")
        self.assertEqual(member, "洪孟楷")
        self.assertIn("依截圖修正", note)

    def test_screen_offset_maps_audio_time_to_video_time(self):
        calls = []

        def fn(t):
            calls.append(t)
            return StripSignal(t=t, left="洪孟楷", right="林宜敬",
                               wall=36000.0)

        # 影像時間 = 音訊時間 + 10
        tr = NameStripTracker(legislators=LEGISLATORS, officials=OFFICIALS,
                              interval=3.0, sample_fn=fn, screen_offset=10.0)
        tr.advance_to(12.0)
        tr.advance_to(15.0)
        self.assertEqual(calls, [22.0, 25.0])
        self.assertFalse(tr.aligner.degraded(15))
        self.assertEqual(tr.aligner.to_yt(12.0), 22.0)

    def test_audio_wall_start_calibrates_offset_from_frame_wall(self):
        # 音訊 t=0 牆鐘 10:00:00；影像 t=0 牆鐘 09:59:40 → 影像比音訊晚 20 秒
        # （音訊 t=0 對應影像 t=20）
        def fn(t):
            return StripSignal(t=t, left="洪孟楷", right="林宜敬",
                               wall=35980.0 + t)

        tr = NameStripTracker(legislators=LEGISLATORS, officials=OFFICIALS,
                              interval=3.0, sample_fn=fn,
                              audio_wall_start=36000.0)
        tr.advance_to(1.0)
        self.assertTrue(tr.aligner.calibrated)
        self.assertEqual(tr.aligner.offset, -20.0)
        self.assertEqual(tr.aligner.to_yt(0.0), 20.0)
        self.assertFalse(tr.aligner.degraded(1.0))

    def test_frame0_ocr_is_not_rerun_every_chunk_when_wall_missing(self):
        # 牆鐘漏讀時不得每個 chunk 重抽 t=0（原 Bug 導致整場卡死）
        calls = []

        def fn(t):
            calls.append(t)
            return StripSignal(t=t, left="洪孟楷", right="林宜敬",
                               wall=None)

        tr = NameStripTracker(legislators=LEGISLATORS, officials=OFFICIALS,
                              interval=3.0, sample_fn=fn,
                              audio_wall_start=36000.0)
        for i in range(1, 121):
            tr.advance_to(float(i))
        self.assertLessEqual(calls.count(0.0), 2,
                             "t=0 校準最多嘗試 2 次，不可每 chunk 重跑")
        self.assertGreaterEqual(len(calls), 30)

    def test_single_bad_wall_reading_does_not_lock_offset(self):
        # 單格 OCR 誤讀（例 05:57）不得讓 offset 鎖到影片外
        calls = []

        def fn(t):
            calls.append(t)
            if t == 0.0:
                return StripSignal(t=t, left="", right="", wall=21466.0)
            return StripSignal(t=t, left="洪孟楷", right="林宜敬",
                               wall=36000.0 + t)

        tr = NameStripTracker(legislators=LEGISLATORS, officials=OFFICIALS,
                              interval=3.0, sample_fn=fn,
                              audio_wall_start=36000.0)
        for i in range(1, 10):
            tr.advance_to(float(i))
        self.assertTrue(tr.aligner.calibrated)
        self.assertEqual(tr.aligner.offset, 0.0)
        self.assertEqual(tr.aligner.to_yt(100.0), 100.0)

    def test_cli_align_flags(self):
        from monitor.cli import build_parser, validate_args
        p = build_parser()
        args = p.parse_args(["--file", "a.mp4", "--screen-video", "b.mp4",
                             "--audio-wall-start", "10:00:00"])
        validate_args(p, args)
        self.assertEqual(args.audio_wall_start, "10:00:00")
        args = p.parse_args(["--file", "a.mp4", "--screen-video", "b.mp4",
                             "--screen-offset", "12.5"])
        validate_args(p, args)
        self.assertEqual(args.screen_offset, 12.5)
        bad = p.parse_args(["--file", "a.mp4", "--screen-video", "b.mp4",
                            "--audio-wall-start", "10:00",
                            "--screen-offset", "1"])
        with self.assertRaises(SystemExit):
            validate_args(p, bad)


class ChooseSpeakerTest(unittest.TestCase):
    def test_handover_to_respondent(self):
        sp, note = choose_speaker("請副署長說明", "萬美玲", "林宜敬",
                                  OFFICIALS)
        self.assertEqual(sp, "林宜敬")
        self.assertIn("交接", note)

    def test_content_cues(self):
        sp, _ = choose_speaker("請問部長，這個預算為什麼增加？",
                               "洪孟楷", "林宜敬")
        self.assertEqual(sp, "洪孟楷")
        sp, _ = choose_speaker("謝謝委員，本部已經在處理",
                               "洪孟楷", "林宜敬")
        self.assertEqual(sp, "林宜敬")

    def test_ambiguous_mouth_arbitration(self):
        sp, note = choose_speaker("這個部分我們再確認", "洪孟楷",
                                  "林宜敬", mouth_fn=lambda: "right")
        self.assertEqual(sp, "林宜敬")
        self.assertIn("嘴型", note)
        sp, note = choose_speaker("這個部分我們再確認", "洪孟楷",
                                  "林宜敬")
        self.assertEqual(sp, "")
        self.assertIn("待核對", note)


class MouthArbitrateTest(unittest.TestCase):
    def test_left_mouth_syncs_audio(self):
        audio = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1]
        left = [0, 2, 0, 2, 0, 2, 0, 2, 0, 2]
        right = [1, 1, 1, 1, 1, 1, 1, 1, 1, 1]
        self.assertEqual(mouth_arbitrate(left, right, audio), "left")
        self.assertEqual(mouth_arbitrate(right, left, audio), "right")

    def test_no_margin_no_judge(self):
        audio = [0, 1, 0, 1, 0, 1]
        same = [0, 2, 0, 2, 0, 2]
        self.assertEqual(mouth_arbitrate(same, same, audio), "")
        self.assertEqual(mouth_arbitrate([1], [1], [1]), "")


class DegradeTest(unittest.TestCase):
    def test_sample_failure_skips(self):
        def boom(t):
            raise RuntimeError("ocr down")
        tr = NameStripTracker(sample_fn=boom)
        self.assertIsNotNone(tr.sample(0))
        self.assertEqual(tr.pair_at(0), ("", "", "", ""))
        member, _ = tr.arbitrate_at(0, "洪孟楷")
        self.assertEqual(member, "洪孟楷")


if __name__ == "__main__":
    unittest.main()
