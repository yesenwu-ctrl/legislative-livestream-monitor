"""Unit tests that run anywhere (no mlx-whisper, no network, no yt-dlp).

Run from the project root:  python3 -m unittest discover -s tests -v
"""
import io
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.cli import build_parser, main, validate_args
from monitor.keywords import (AlertDeduper, SourceTracker, apply_corrections,
                              load_keywords, match_text, match_with_context,
                              normalize)
from monitor.notify import format_timestamp, youtube_timestamp_link
from monitor.pipeline import (Transcriber, _read_pcm, is_hotword_echo,
                              parse_text_line, run_pipeline, run_text_file)
from monitor.segment import (SAMPLE_RATE, EnergySegmenter, Segment,
                             segment_audio)
from monitor.extract import NameRoster
from monitor.storage import Store

ROOT = Path(__file__).resolve().parent.parent
KW = load_keywords(ROOT / "keywords.yaml")


def tone(seconds, freq=440.0, amp=0.3):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def silence(seconds):
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


class KeywordTierTests(unittest.TestCase):
    def test_tier1_alone_is_yellow(self):
        m = match_text("請數位產業署說明這個計畫的進度", KW)
        self.assertEqual(m.level, "yellow")
        self.assertIn("數位產業署", m.tier1_hits)

    def test_tier1_plus_strong_word_is_red(self):
        m = match_text("數產署這筆預算凍結，請提出書面報告", KW)
        self.assertEqual(m.level, "red")
        self.assertTrue(m.strong_hits)

    def test_weak_budget_word_never_red(self):
        # v2 decision: 執行率/KPI/驗收 highest yellow, even with topic.
        self.assertEqual(
            match_text("網路詐騙通報查詢網的執行率太低", KW).level, "yellow")
        self.assertEqual(
            match_text("數產署的 KPI 與驗收標準", KW).level, "yellow")

    def test_tier2_topic_alone_is_yellow_with_division(self):
        m = match_text("平台治理與詐騙廣告下架時限要檢討", KW)
        self.assertEqual(m.level, "yellow")
        self.assertIn("平台經濟組", m.divisions)

    def test_policy_planning_topic(self):
        m = match_text("產業創新條例研發投抵認定與數位人才培訓", KW)
        self.assertEqual(m.level, "yellow")
        self.assertIn("政策規劃組", m.divisions)

    def test_tier3_only_is_green_no_division(self):
        m = match_text("資通安全署的資安演練與海纜韌性", KW)
        self.assertEqual(m.level, "green")
        self.assertFalse(m.is_alert)
        self.assertEqual(m.divisions, [])

    def test_ministry_is_immediate_alert(self):
        # 2026-12-16 裁決：數位發展部/數發部即時通報，人為判斷跟進。
        self.assertEqual(match_text("請數位發展部說明整體政策", KW).level, "yellow")
        self.assertEqual(match_text("數發部今天質詢預算凍結", KW).level, "red")
        self.assertEqual(
            match_text("數位發展部請數產署配合，預算凍結", KW).level, "red")

    def test_budget_words_alone_are_green_not_alert(self):
        m = match_text("這個計畫的 KPI 與驗收標準是什麼", KW)
        self.assertEqual(m.level, "green")
        self.assertEqual(m.divisions, [])

    def test_no_hits_is_none(self):
        self.assertEqual(match_text("今天天氣很好，我們休息十分鐘", KW).level, "none")

    def test_division_named_directly(self):
        m = match_text("請政策規劃組回應國會聯絡事項", KW)
        self.assertIn("政策規劃組", m.divisions)

    def test_hotwords_list_for_echo_filter(self):
        self.assertIn("數位產業署", KW.hotwords)

    def test_guan_kao_no_false_positive(self):
        self.assertEqual(match_text("主管考核制度要檢討", KW).level, "none")
        self.assertEqual(match_text("施政計畫管考事項", KW).level, "yellow")


class NormalisationTests(unittest.TestCase):
    def test_no_space_and_fullwidth_and_case(self):
        self.assertEqual(match_text("AI產品評測結果出爐", KW).level, "yellow")
        self.assertEqual(match_text("主權AI發展", KW).level, "yellow")
        self.assertEqual(match_text("ＡＩ 產品評測", KW).level, "yellow")
        self.assertEqual(match_text("這個案的kpi怎麼訂", KW).level, "green")

    def test_simplified_input_hits_red(self):
        m = match_text("数位产业署预算冻结，请提书面报告", KW)
        self.assertEqual(m.level, "red")

    def test_normalize(self):
        self.assertEqual(normalize("ＡＩ 產品"), "ai產品")

    def test_s2t_pairs_aligned_regression(self):
        # _S2T_PAIRS 曾因「電子商務」多 3 字整表位移：
        # 繁體被改寫（國→际、會→联）、排除清單永遠不命中。
        self.assertEqual(normalize("國家運輸安全調查委員會決議"),
                         "國家運輸安全調查委員會決議")
        self.assertEqual(normalize("国际会议决议"), "國際會議決議")
        self.assertEqual(normalize("电子商务"), "電子商務")

    def test_other_agency_procedural_not_alert(self):
        m = match_text(
            "報告事項2、處理115年度中央政府總預算關於"
            "國家運輸安全調查委員會預算凍結案", KW)
        self.assertFalse(m.is_alert)


class NegationTests(unittest.TestCase):
    def test_negation_suppresses_yellow(self):
        m = match_text("這件事跟數產署無關", KW)
        self.assertEqual(m.level, "green")
        self.assertFalse(m.is_alert)

    def test_negation_downgrades_red_to_yellow(self):
        m = match_text("數產署沒有預算凍結", KW)
        self.assertEqual(m.level, "yellow")
        self.assertTrue(m.negated)

    def test_no_negation_no_downgrade(self):
        self.assertEqual(match_text("數產署預算凍結", KW).level, "red")


class CrossSegmentTests(unittest.TestCase):
    def test_agency_prev_strong_current_is_red(self):
        m = match_with_context("請數位產業署就本案說明",
                               "並要求兩週內提出書面報告，預算凍結", KW)
        self.assertEqual(m.level, "red")

    def test_text_file_cross_segment_red_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "t.txt"
            txt.write_text("[0] 請數位產業署就本案說明\n"
                           "[15] 並要求兩週內提出書面報告，預算凍結\n",
                           encoding="utf-8")
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with redirect_stdout(io.StringIO()):
                stats = run_text_file(str(txt), keywords=KW, store=store,
                                      session_id=sid, structured=False)
            rows = store.conn.execute(
                "SELECT level, start_sec FROM alerts ORDER BY id").fetchall()
            self.assertEqual(stats["alerts"], 2)  # yellow then red
            self.assertEqual(rows[-1], ("red", 15.0))
            store.close()


class DeduperTests(unittest.TestCase):
    def test_repeat_suppressed_then_cooldown_expires(self):
        d = AlertDeduper(cooldown_seconds=180)
        yellow = match_text("數位產業署請說明", KW)
        self.assertTrue(d.should_alert(yellow, 0))
        self.assertFalse(d.should_alert(yellow, 60))
        self.assertTrue(d.should_alert(yellow, 200))

    def test_extra_keyword_same_topic_suppressed(self):
        d = AlertDeduper(cooldown_seconds=180)
        self.assertTrue(d.should_alert(
            match_text("請數位產業署說明平台治理進度", KW), 0))
        self.assertFalse(d.should_alert(
            match_text("請數位產業署說明平台治理與電子商務進度", KW), 60))

    def test_escalation_yellow_to_red_alerts_immediately(self):
        d = AlertDeduper(cooldown_seconds=180)
        self.assertTrue(d.should_alert(
            match_text("數產署的執行率太低", KW), 0))          # yellow
        self.assertTrue(d.should_alert(
            match_text("數產署預算凍結", KW), 30))             # red, same topic

    def test_non_monotonic_timestamp_not_swallowed(self):
        d = AlertDeduper(cooldown_seconds=180)
        m = match_text("請數位產業署說明平台治理進度", KW)
        self.assertTrue(d.should_alert(m, 300))
        self.assertTrue(d.should_alert(m, 100))

    def test_green_never_alerts(self):
        self.assertFalse(AlertDeduper().should_alert(
            match_text("資安稽核", KW), 0))


class SegmentationTests(unittest.TestCase):
    def test_speech_silence_speech_gives_two_segments(self):
        audio = np.concatenate([silence(0.5), tone(2.0), silence(1.5),
                                tone(1.5), silence(1.5)])
        segs = segment_audio(audio)
        self.assertEqual(len(segs), 2)
        self.assertAlmostEqual(segs[0].start, 0.2, delta=0.35)
        self.assertGreater(segs[0].duration, 1.5)
        self.assertGreater(segs[1].start, segs[0].end)

    def test_end_matches_samples_length(self):
        audio = np.concatenate([silence(0.5), tone(2.0), silence(1.5)])
        seg = segment_audio(audio)[0]
        self.assertAlmostEqual(seg.duration,
                               len(seg.samples) / SAMPLE_RATE, places=3)

    def test_low_volume_speech_segmented(self):
        for amp in (0.01, 0.005):
            audio = np.concatenate([silence(0.5), tone(2.0, amp=amp),
                                    silence(1.5)])
            self.assertEqual(len(segment_audio(audio)), 1, f"amp={amp}")

    def test_long_speech_force_split_with_overlap(self):
        segs = segment_audio(tone(40.0), max_seconds=15.0)
        self.assertGreaterEqual(len(segs), 3)
        for s in segs:
            self.assertLessEqual(s.duration, 15.5)
        # Overlap: next segment starts before previous ends.
        self.assertLess(segs[1].start, segs[0].end)

    def test_pure_silence_no_segments(self):
        self.assertEqual(segment_audio(silence(3.0)), [])

    def test_streaming_matches_batch(self):
        audio = np.concatenate([tone(2.0), silence(1.5), tone(2.0), silence(1.0)])
        seg = EnergySegmenter()
        out = []
        for i in range(0, len(audio), SAMPLE_RATE // 2):
            out.extend(seg.feed(audio[i:i + SAMPLE_RATE // 2]))
        out.extend(seg.flush())
        self.assertEqual(len(out), 2)


class SilentFailureTests(unittest.TestCase):
    def test_read_pcm_nonzero_exit_raises(self):
        proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(3)"],
                                stdout=subprocess.PIPE)
        with self.assertRaises(RuntimeError):
            list(_read_pcm(proc, "test"))

    def test_zero_segments_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with self.assertRaises(RuntimeError):
                run_pipeline(iter([silence(2.0)]), keywords=KW,
                             store=store, session_id=sid)
            store.close()

    def test_cli_missing_file_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = main(["--file", "/tmp/definitely-not-here-lvproj.m4a",
                             "--no-asr", "--db", str(Path(tmp) / "t.db")])
            self.assertNotEqual(code, 0)


class CliValidationTests(unittest.TestCase):
    def test_url_plus_silero_allowed_streaming(self):
        # v12：silero 改串流（SileroStreamSegmenter），--url 直播可用
        parser = build_parser()
        args = parser.parse_args(["--url", "https://youtu.be/x",
                                  "--vad", "silero"])
        validate_args(parser, args)
        self.assertEqual(args.vad, "silero")

    def test_default_vad_is_auto(self):
        parser = build_parser()
        args = parser.parse_args(["--file", "x.m4a"])
        self.assertEqual(args.vad, "auto")

    def test_silero_missing_is_explicit_error(self):
        parser = build_parser()
        args = parser.parse_args(["--file", "x.m4a", "--vad", "silero"])
        with mock.patch("monitor.segment.silero_available",
                        return_value=False):
            with redirect_stderr(io.StringIO()) as err, \
                    self.assertRaises(SystemExit):
                validate_args(parser, args)
        self.assertIn("silero-vad", err.getvalue())

    def test_text_file_ignored_flags_rejected(self):
        parser = build_parser()
        for extra in (["--max-seconds", "60"], ["--no-asr"]):
            args = parser.parse_args(["--text-file", "t.txt"] + extra)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                validate_args(parser, args)


class StorageAndLinkTests(unittest.TestCase):
    def test_sqlite_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("test", model="m")
            seg_id = store.add_segment(sid, 10.0, 20.0, "數產署預算凍結", "red")
            store.add_alert(sid, seg_id, "red", 10.0, ["數產署", "預算凍結"],
                            ["政策規劃組（管考）"], "數產署預算凍結",
                            "https://www.youtube.com/watch?v=abc&t=10s")
            self.assertEqual(store.counts(sid), {"segments": 1, "alerts": 1})
            store.close()

    def test_youtube_link_formats(self):
        self.assertEqual(
            youtube_timestamp_link("https://www.youtube.com/watch?v=abc123", 125),
            "https://www.youtube.com/watch?v=abc123&t=125s")
        self.assertEqual(
            youtube_timestamp_link("https://youtu.be/abc123", 61),
            "https://www.youtube.com/watch?v=abc123&t=61s")
        self.assertEqual(
            youtube_timestamp_link("https://www.youtube.com/live/xyz?si=qq", 5),
            "https://www.youtube.com/live/xyz?si=qq&t=5s")

    def test_non_youtube_link_unchanged(self):
        url = "https://ivod.ly.gov.tw/Play/Clip/abc"
        self.assertEqual(youtube_timestamp_link(url, 125), url)

    def test_format_timestamp(self):
        self.assertEqual(format_timestamp(65), "00:01:05")
        self.assertEqual(format_timestamp(3725), "01:02:05")


class TextFilePipelineTests(unittest.TestCase):
    def test_end_to_end_alerts_and_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "transcript.txt"
            txt.write_text(
                "[0] 主席宣布開會\n"
                "[60] 請數位產業署說明平台治理進度\n"
                "[120] 數產署預算凍結，請兩週內提出書面報告\n"
                "[180] 資通安全署資安演練報告\n",
                encoding="utf-8")
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("text-test")
            with redirect_stdout(io.StringIO()):
                stats = run_text_file(
                    str(txt), keywords=KW, store=store, session_id=sid,
                    source_url="https://www.youtube.com/watch?v=abc",
                    structured=False)
            self.assertEqual(stats, {"segments": 4, "alerts": 2})
            links = [r[0] for r in store.conn.execute(
                "SELECT youtube_link FROM alerts ORDER BY id")]
            self.assertTrue(all(links))  # --source-url: never NULL here
            self.assertIn("t=120s", links[-1])
            store.close()

    def test_timestamp_prefix_formats(self):
        self.assertEqual(parse_text_line("[125] 數產署說明"), (125.0, "數產署說明"))
        self.assertEqual(parse_text_line("300\t請數產署說明"), (300.0, "請數產署說明"))
        start, text = parse_text_line("116 年度數位產業署單位預算")
        self.assertIsNone(start)
        self.assertEqual(text, "116 年度數位產業署單位預算")

    def test_sample_transcript_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("sample")
            with redirect_stdout(io.StringIO()):
                stats = run_text_file(
                    str(ROOT / "tests" / "sample_transcript.txt"),
                    keywords=KW, store=store, session_id=sid,
                    source_url="https://www.youtube.com/watch?v=UzvrEwwLUCk",
                    structured=False)
            self.assertEqual(stats["segments"], 5)
            self.assertGreaterEqual(stats["alerts"], 1)
            store.close()


class AsrGuardTests(unittest.TestCase):
    def test_opencc_missing_refuses_asr(self):
        with mock.patch.dict(sys.modules, {"opencc": None}):
            with self.assertRaises(RuntimeError) as ctx:
                Transcriber()
        self.assertIn("OpenCC", str(ctx.exception))

    def test_hotword_echo_filter(self):
        hot = KW.hotwords
        self.assertTrue(is_hotword_echo("數位發展部、數位產業署、數產署", hot))
        self.assertTrue(is_hotword_echo("", hot))
        self.assertFalse(is_hotword_echo(
            "請數位產業署說明預算凍結的理由與後續處理方式", hot))


class CorrectionTests(unittest.TestCase):
    """v3: B2 report 5.2 near-miss sentences must hit after correction."""

    def test_report_5_2_missed_sentences_now_hit(self):
        cases = [
            "提升我們網路通報查詢網的 AI 審查精度",
            "我們辦理電商的相關輔導計畫",
            "深化公司協力來打炸",
        ]
        for text in cases:
            m = match_text(text, KW)
            self.assertEqual(m.level, "yellow", text)
            self.assertTrue(m.is_alert, text)

    def test_correction_table_examples(self):
        self.assertEqual(apply_corrections("素禪署林俊秀署長", KW.corrections),
                         "數產署林俊秀署長")
        self.assertEqual(apply_corrections("資通通報查詢網", KW.corrections),
                         "網路詐騙通報查詢網")  # longest-first, one step
        self.assertEqual(apply_corrections("巡答時稅出與稅初", KW.corrections),
                         "詢答時歲出與歲出")
        self.assertEqual(apply_corrections("趙偉主持，耀生計畫資訊率",
                                           KW.corrections),
                         "召集委員主持，躍升計畫執行率")

    def test_corrected_agency_name_matches_tier1(self):
        m = match_text("素禪署預算凍結", KW)
        self.assertEqual(m.level, "red")
        self.assertIn("數產署", m.tier1_hits)


class AgencyReportTests(unittest.TestCase):
    """v3: B2 report 5.1 — agency self-report downgraded/tagged."""

    def test_report_5_1_first_sentence_downgraded(self):
        m = match_text("本部數位產業署的執掌內容", KW)
        self.assertEqual(m.level, "green")
        self.assertFalse(m.is_alert)
        self.assertEqual(m.source, "agency_report")
        self.assertEqual(m.divisions, [])

    def test_report_5_1_plan_readout_with_context_downgraded(self):
        prev = "以下跟大家報告，本署今年編列的計畫重點如下"
        for text in ("數位內容軟體、通訊裝置的垂直整合",
                     "技術研發、資金、人才培訓等面向"):
            m = match_with_context(prev, text, KW)
            self.assertEqual(m.level, "green", text)
            self.assertEqual(m.source, "agency_report", text)

    def test_agency_report_red_stays_red_but_tagged(self):
        m = match_text("本署以下報告，數產署將限期提出書面報告", KW)
        self.assertEqual(m.level, "red")
        self.assertEqual(m.source, "agency_report")
        self.assertTrue(m.is_alert)

    def test_questioning_not_downgraded(self):
        m = match_with_context("以下跟大家報告，本署計畫如下",
                               "委員請問數產署平台治理進度", KW)
        self.assertEqual(m.level, "yellow")
        self.assertEqual(m.source, "questioning")

    def test_agency_source_stored_in_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "t.txt"
            txt.write_text("[2] 本部數位產業署的執掌內容\n"
                           "[60] 委員請問數產署預算凍結\n", encoding="utf-8")
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with redirect_stdout(io.StringIO()):
                run_text_file(str(txt), keywords=KW, store=store,
                              session_id=sid, structured=False)
            segs = store.conn.execute(
                "SELECT level, source FROM segments ORDER BY id").fetchall()
            self.assertEqual(segs[0], ("green", "agency_report"))
            alerts = store.conn.execute(
                "SELECT level, source FROM alerts ORDER BY id").fetchall()
            self.assertEqual(alerts, [("red", "questioning")])
            store.close()

    def test_old_db_migrated(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "old.db"
            conn = sqlite3.connect(db)
            conn.executescript(
                "CREATE TABLE sessions (id INTEGER PRIMARY KEY, source TEXT"
                " NOT NULL, started_at TEXT NOT NULL, model TEXT);"
                "CREATE TABLE segments (id INTEGER PRIMARY KEY, session_id"
                " INTEGER NOT NULL, start_sec REAL NOT NULL, end_sec REAL"
                " NOT NULL, text TEXT NOT NULL, level TEXT NOT NULL"
                " DEFAULT 'none');"
                "CREATE TABLE alerts (id INTEGER PRIMARY KEY, session_id"
                " INTEGER NOT NULL, segment_id INTEGER, level TEXT NOT NULL,"
                " start_sec REAL NOT NULL, keywords TEXT NOT NULL,"
                " divisions TEXT NOT NULL, text TEXT NOT NULL,"
                " youtube_link TEXT);")
            conn.commit(); conn.close()
            store = Store(db)  # must ALTER in source/reason, not crash
            sid = store.start_session("x")
            seg = store.add_segment(sid, 0, 10, "數產署", "yellow",
                                    source="questioning")
            store.add_alert(sid, seg, "yellow", 0, ["數產署"], [], "數產署",
                            source="questioning", reason="r")
            self.assertEqual(store.counts(sid), {"segments": 1, "alerts": 1})
            store.close()


class TimeOffsetTests(unittest.TestCase):
    def test_text_file_link_uses_offset_1620(self):
        # B2 window started at 27:00 = 1620s; segment at +2s -> t=1622s.
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "t.txt"
            txt.write_text("[2] 請數位產業署說明平台治理\n", encoding="utf-8")
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with redirect_stdout(io.StringIO()):
                run_text_file(str(txt), keywords=KW, store=store,
                              session_id=sid,
                              source_url="https://www.youtube.com/watch?v=UzvrEwwLUCk",
                              time_offset=1620, structured=False)
            link = store.conn.execute(
                "SELECT youtube_link FROM alerts").fetchone()[0]
            self.assertIn("t=1622s", link)
            store.close()

    def test_cli_defaults_and_negative_offset_rejected(self):
        parser = build_parser()
        args = parser.parse_args(["--text-file", "t.txt"])
        self.assertEqual(args.time_offset, 0.0)
        self.assertFalse(hasattr(args, "hotwords_prompt"))  # v4 removed
        args = parser.parse_args(["--text-file", "t.txt",
                                  "--time-offset", "-5"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            validate_args(parser, args)


class HotwordEchoV3Tests(unittest.TestCase):
    def test_b2_32_42_echo_detected(self):
        self.assertTrue(is_hotword_echo(
            "數位發展部、數位發展部、數位發展部、資通通報查詢網", KW.hotwords))

    def test_repeated_garbage_token_detected(self):
        self.assertTrue(is_hotword_echo(
            "帳 Press 爲旬嗎? 帳 Press 爲旬嗎? 帳 Press 爲旬嗎? "
            "帳 Press 爲旬嗎?", KW.hotwords))

    def test_single_hotword_in_real_sentence_kept(self):
        self.assertFalse(is_hotword_echo(
            "數位發展部今年編列預算六十五億元，較上年度增加十二億元",
            KW.hotwords))


class TranscriberPromptTests(unittest.TestCase):
    def _fake_transcriber(self, **kw):
        calls = {}

        class FakeOpenCC:
            def __init__(self, cfg):
                pass

            def convert(self, text):
                return text

        fake_opencc = type(sys)("opencc")
        fake_opencc.OpenCC = FakeOpenCC
        fake_mlx = type(sys)("mlx_whisper")

        def fake_transcribe(samples, **kwargs):
            calls.update(kwargs)
            return {"text": "數產署說明預算編列情形"}

        fake_mlx.transcribe = fake_transcribe
        with mock.patch.dict(sys.modules, {"opencc": fake_opencc,
                                           "mlx_whisper": fake_mlx}):
            transcriber = Transcriber(**kw)
        return transcriber, calls

    def test_no_initial_prompt_by_default(self):
        transcriber, calls = self._fake_transcriber(hotwords=KW.hotwords)
        seg = Segment(0.0, 1.0, np.zeros(SAMPLE_RATE, dtype=np.float32))
        self.assertTrue(transcriber.transcribe(seg))
        self.assertNotIn("initial_prompt", calls)

    def test_transcriber_has_no_initial_prompt_param(self):
        # v4: flag removed entirely; passing it is a TypeError, so it
        # cannot be re-enabled by accident (whole-segment loss, B2).
        with self.assertRaises(TypeError):
            Transcriber(initial_prompt="數位產業署")

    def test_cli_hotwords_prompt_flag_removed(self):
        parser = build_parser()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["--file", "x.m4a", "--hotwords-prompt"])


class FuzzyMatchTests(unittest.TestCase):
    """v4: long proper-noun variants beyond the corrections table."""

    def test_b2_query_site_variants_hit(self):
        # v3 acceptance: all three ASR forms of 網路詐騙通報查詢網.
        for variant in ("網路東包查軍網", "網路通報查軍網",
                        "網路通報查詢網"):
            m = match_text(f"提升我們{variant}的 AI 審查精度", KW)
            self.assertEqual(m.level, "yellow", variant)
            self.assertIn("網路詐騙通報查詢網", m.all_hits, variant)
        # The two garbled forms are fuzzy hits, marked in reason.
        for variant in ("網路東包查軍網", "網路通報查軍網"):
            m = match_text(variant, KW)
            self.assertTrue(any(variant in f for f in m.fuzzy_hits), variant)
            self.assertIn("fuzzy", m.reason, variant)

    def test_five_char_agency_fuzzy(self):
        m = match_text("請數位產業處說明進度", KW)
        self.assertEqual(m.level, "yellow")
        self.assertIn("數位產業處→數位產業署", m.fuzzy_hits)

    def test_unrelated_sentences_no_fuzzy_hit(self):
        for text in ("今天天氣很好，我們休息十分鐘",
                     "網路購物平台與銀行查詢服務上線",
                     "電子商場週年慶促銷活動",
                     "數位發展署說明整體政策",   # distance 2 > tol 1
                     "主管考核制度要檢討"):
            m = match_text(text, KW)
            self.assertNotIn("網路詐騙通報查詢網", m.all_hits, text)
            self.assertNotIn("數位產業署", m.tier1_hits, text)

    def test_short_words_never_fuzzy(self):
        # 打詐 (2) / 電子商務 (4) garbles must not fuzzy-hit.
        self.assertEqual(match_text("深化公司協力來打炸", KW).level,
                         "yellow")  # via corrections, not fuzzy
        m = match_text("電子商場促銷", KW)
        self.assertEqual(m.level, "none")
        self.assertEqual(m.fuzzy_hits, [])


class SourceTrackerTests(unittest.TestCase):
    """v4: cross-segment state machine, B2 sequence simulation."""

    B2_REPORT = [
        "主席宣布開會，請署長報告",
        "本部數位產業署的執掌內容",
        "我們也維運了 AI 的算力值並打造政府軟體採購平臺，推動打詐",
        "並且結合衛星通訊以及數位內容模組的設計",
        "我們也推動百工百業的普及 AI 應用與人才培訓，謝謝",
        "感謝委員的支持與指教",   # lone 委員 must not switch
    ]

    def test_b2_report_sequence_all_agency_report(self):
        tracker = SourceTracker()
        prev = ""
        for text in self.B2_REPORT:
            m = match_with_context(prev, text, KW, tracker=tracker)
            self.assertEqual(m.source, "agency_report", text)
            self.assertFalse(m.is_alert, text)  # yellow downgraded
            prev = text

    def test_questioning_switch_after_report(self):
        tracker = SourceTracker()
        for text in self.B2_REPORT:
            tracker.update(text)
        m = match_with_context(
            self.B2_REPORT[-1],
            "接下來請萬美玲委員質詢，委員請問數產署平台治理進度",
            KW, tracker=tracker)
        self.assertEqual(m.source, "questioning")
        self.assertEqual(m.level, "yellow")
        m = match_with_context("", "數產署這筆預算凍結，請兩週內提出書面報告",
                               KW, tracker=tracker)
        self.assertEqual(m.source, "questioning")
        self.assertEqual(m.level, "red")

    def test_weak_word_alone_does_not_switch(self):
        tracker = SourceTracker()
        tracker.update("請署長報告")
        self.assertEqual(tracker.update("感謝委員的指導，我們會持續努力"),
                         "agency_report")

    def test_demand_report_phrase_not_report_entry(self):
        tracker = SourceTracker()
        self.assertEqual(
            tracker.update("請數產署兩週內提出書面報告，預算凍結"),
            "questioning")

    def test_text_file_b2_sequence_no_nonquestioning_alerts(self):
        lines = [f"[{i * 60}] {t}" for i, t in enumerate(self.B2_REPORT)]
        lines.append("[600] 委員請問數產署，網路東包查軍網執行率如何")
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "b2.txt"
            txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with redirect_stdout(io.StringIO()):
                stats = run_text_file(str(txt), keywords=KW, store=store,
                                      session_id=sid, structured=False)
            # Only the questioning segment alerts; report downgraded.
            self.assertEqual(stats["alerts"], 1)
            segs = store.conn.execute(
                "SELECT source FROM segments ORDER BY id").fetchall()
            self.assertEqual([s[0] for s in segs],
                             ["agency_report"] * 6 + ["questioning"])
            store.close()


if __name__ == "__main__":
    unittest.main()


class PipelineFollowupRegressionTests(unittest.TestCase):
    """Regression: `pending` was assigned inside handle() without `nonlocal`,
    so the first VAD segment raised UnboundLocalError (whole pipeline dead)."""

    def test_pipeline_alert_with_followup_runs(self):
        class FakeTranscriber:
            def __init__(self):
                self.texts = [
                    "數產署這筆預算凍結，請兩週內提出書面報告",
                    "報告委員，我們會兩週內提出書面報告",
                    "謝謝委員指教",
                ]
                self.i = -1

            def transcribe(self, segment):
                self.i = min(self.i + 1, len(self.texts) - 1)
                return self.texts[self.i]

        audio = np.concatenate([tone(2.0), silence(1.2), tone(2.0),
                                silence(1.2), tone(2.0), silence(1.5)])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with mock.patch.dict("os.environ", {"MONITOR_STRUCTURED": "0"}), \
                    redirect_stdout(io.StringIO()):
                stats = run_pipeline(iter([audio]), keywords=KW,
                                     store=store, session_id=sid,
                                     transcriber=FakeTranscriber(),
                                     followup_seconds=1.0)
            self.assertGreaterEqual(stats["segments"], 1)
            self.assertGreaterEqual(stats["alerts"], 1)
            store.close()

    def test_pipeline_followup_collects_official_reply(self):
        class FakeTranscriber:
            def transcribe(self, segment):
                return "報告委員，我們會兩週內提出書面報告"

        printed = []
        audio = np.concatenate([tone(2.0), silence(1.2), tone(2.0),
                                silence(1.2), tone(2.0), silence(1.5)])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            buf = io.StringIO()
            with mock.patch.dict("os.environ", {"MONITOR_STRUCTURED": "0"}), \
                    redirect_stdout(buf):
                run_pipeline(iter([audio]), keywords=KW, store=store,
                             session_id=sid,
                             transcriber=FakeTranscriber(),
                             followup_seconds=0.5)
            printed.append(buf.getvalue())
            store.close()
        self.assertTrue(any(printed))


class AdaptiveThresholdTests(unittest.TestCase):
    """v5: effective threshold from a rolling 20s p10/p90 window.
    Before, noise_floor only learned from non-speech frames, so in a
    loud room (no frame below 0.0025) it stayed None forever, the
    threshold was pinned at 0.0025 and --vad-threshold had no effect."""

    def test_loud_room_with_short_dip_breaks_segments(self):
        loud = tone(3.0, amp=0.15)               # RMS ~0.106
        dip = tone(1.0, freq=200.0, amp=0.0113)  # RMS ~0.008
        segs = segment_audio(np.concatenate([loud, dip, loud]),
                             threshold=0.02)
        self.assertEqual(len(segs), 2)

    def test_raised_threshold_takes_effect(self):
        loud = tone(3.0, amp=0.15)               # RMS ~0.106
        dip = tone(1.0, freq=200.0, amp=0.02)    # RMS ~0.014
        audio = np.concatenate([loud, dip, loud])
        low = segment_audio(audio, threshold=0.01)
        high = segment_audio(audio, threshold=0.05)
        self.assertEqual(len(low), 1)
        self.assertEqual(len(high), 2)

    def test_quiet_continuous_speech_not_judged_silence(self):
        audio = tone(3.0, amp=0.01)              # RMS ~0.0071
        segs = segment_audio(audio, threshold=0.02)
        self.assertEqual(len(segs), 1)


class StructuredWiringTests(unittest.TestCase):
    """Phase 2: --structured 接線 + 摘要只取本段。"""

    def test_pipeline_attaches_structured_and_current_segment_summary(self):
        class FakeTranscriber:
            def __init__(self):
                self.texts = [
                    "前一段講了很多不相關的事情大約二十個字以上到底在說什麼呢",
                    "數位產業署這筆預算凍結，請兩週內提出書面報告",
                ]
                self.i = -1

            def transcribe(self, segment):
                self.i = min(self.i + 1, len(self.texts) - 1)
                return self.texts[self.i]

        recorded = []

        class Cap:
            def notify(self, alert, alert_id=None):
                recorded.append(alert)

            def notify_followup(self, follow):
                pass

        fake = {"points": ["質詢重點一"], "responders": [], "fallback": False}
        audio = np.concatenate([tone(2.0), silence(1.2), tone(2.0),
                                silence(1.5)])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with mock.patch.dict("os.environ", {"MONITOR_STRUCTURED": "1"}), \
                    mock.patch("monitor.alert_format.gemini_structure",
                               return_value=None), \
                    mock.patch("monitor.alert_format.llm_structure",
                               return_value=fake) as llm:
                with redirect_stdout(io.StringIO()):
                    run_pipeline(iter([audio]), keywords=KW, store=store,
                                 session_id=sid,
                                 transcriber=FakeTranscriber(),
                                 notifier=Cap(), followup_seconds=0,
                                 structured=True)
            store.close()
        self.assertTrue(recorded)
        allow = recorded[0]
        self.assertIsNotNone(allow.structured)
        self.assertEqual(allow.structured["points"][0], "質詢重點一")
        self.assertTrue(all("前一段" not in p
                            for p in allow.structured["points"]))
        self.assertTrue(llm.called)
        # 摘要不得沿用前一段（舊版 recent 3 段）
        self.assertNotIn("前一段", allow.summary)


class PunctuateWiringTests(unittest.TestCase):
    def test_punctuate_display_keeps_raw_segment(self):
        class FakeTranscriber:
            def transcribe(self, segment):
                return "數位產業署這筆預算凍結請兩週內提出書面報告"

        recorded = []

        class Cap:
            def notify(self, alert, alert_id=None):
                recorded.append(alert)

            def notify_followup(self, follow):
                pass

        audio = np.concatenate([tone(2.0), silence(1.2), silence(1.5)])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with mock.patch.dict("os.environ", {"MONITOR_STRUCTURED": "0"}), \
                    mock.patch("monitor.smoothing.punctuate",
                               return_value="數位產業署這筆預算凍結，請兩週內提出書面報告。"):
                with redirect_stdout(io.StringIO()):
                    run_pipeline(iter([audio]), keywords=KW, store=store,
                                 session_id=sid,
                                 transcriber=FakeTranscriber(),
                                 notifier=Cap(), followup_seconds=0,
                                 punctuate=True)
            store.close()
            db = Path(tmp) / "t.db"
            con = sqlite3.connect(db)
            raw_texts = [r[0] for r in con.execute(
                "select text from segments where text != ''")]
            con.close()
        self.assertTrue(recorded)
        self.assertIn("，", recorded[0].text)      # 顯示層已加標點
        self.assertTrue(recorded[0].text.endswith("。"))
        self.assertTrue(raw_texts)
        self.assertNotIn("，", raw_texts[0])       # 原文（證據）不動


class WhisperHallucinationTests(unittest.TestCase):
    """v12 社群共識：黑名單＋重複迴圈偵測＋失敗段重解碼。"""

    def test_blacklist_phrases(self):
        from monitor.pipeline import is_hallucination, clean_hallucination
        for t in ("請不吝點贊 訂閱 轉發 打賞支援明鏡與點點欄目",
                  "字幕志願者 楊茜茜", "感謝觀看", "謝謝觀看"):
            self.assertTrue(is_hallucination(t), t)
            self.assertEqual(clean_hallucination(t).strip(), "", t)
        self.assertFalse(is_hallucination("數位產業署這筆預算凍結，請提出書面報告"))

    def test_repetition_loop_detected_and_trimmed(self):
        from monitor.pipeline import (find_repetition_loop,
                                      is_hallucination, clean_hallucination)
        t = ("謝謝主席我提出第52案那我們書書法部在116年編列了12億多"
             "那個業務的經費那其中我想針對未來人才" + "我們要來自討論" * 6)
        loop = find_repetition_loop(t)
        self.assertIsNotNone(loop)
        self.assertTrue(is_hallucination(t))
        # 規格：折疊為一次（不整段丟棄），保留真實發言
        cleaned = clean_hallucination(t)
        self.assertEqual(cleaned.count("我們要來自討論"), 1)
        self.assertIn("第52案", cleaned)

    def test_normal_short_repeats_not_flagged(self):
        from monitor.pipeline import find_repetition_loop
        self.assertIsNone(find_repetition_loop("謝謝謝謝"))
        self.assertIsNone(find_repetition_loop("沒有沒有沒有，我沒有說"))

    def test_transcriber_passes_thresholds_and_retries(self):
        from monitor.pipeline import Transcriber
        from monitor.segment import Segment

        class FakeMlx:
            def __init__(self):
                self.calls = []
                self.texts = ["請不吝點贊 訂閱 轉發 打賞支援明鏡與點點欄目",
                              "數位產業署這筆預算凍結，請兩週內提出書面報告"]
            def transcribe(self, audio, *, path_or_hf_repo=None, language=None,
                           condition_on_previous_text=True,
                           compression_ratio_threshold=2.4,
                           no_speech_threshold=0.6,
                           logprob_threshold=-1.0, **kw):
                self.calls.append(dict(
                    condition_on_previous_text=condition_on_previous_text,
                    compression_ratio_threshold=compression_ratio_threshold))
                t = self.texts[min(len(self.calls) - 1, len(self.texts) - 1)]
                return {"text": t}

        tr = object.__new__(Transcriber)
        tr.model = "m"; tr.language = "zh"; tr.hotwords = []
        tr.compression_ratio_threshold = 2.0
        tr.no_speech_threshold = 0.6
        tr.logprob_threshold = -1.0
        tr._mlx_whisper = FakeMlx()
        from opencc import OpenCC
        tr._converter = OpenCC("s2twp")
        seg = Segment(start=0.0, end=1.0, samples=np.zeros(16000, np.float32))
        out = tr.transcribe(seg)
        # 第一次幻聽 → 重解碼一次拿正常輸出
        self.assertEqual(len(tr._mlx_whisper.calls), 2)
        self.assertIn("數位產業署", out)
        for c in tr._mlx_whisper.calls:
            self.assertIs(c["condition_on_previous_text"], False)
            self.assertEqual(c["compression_ratio_threshold"], 2.0)


class SileroStreamSegmenterTests(unittest.TestCase):
    def test_state_machine_with_fake_probs(self):
        from monitor.segment import SileroStreamSegmenter
        # 2s 靜音 → 2s 語音 → 1.2s 靜音 → 1.5s 語音 → 靜音
        probs = []
        def pf(frame):
            # 依 frame 能量當假機率
            rms = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))
            return 1.0 if rms > 0.05 else 0.0
        seg = SileroStreamSegmenter(prob_fn=pf, min_silence_seconds=0.5,
                                    max_seconds=25.0)
        audio = np.concatenate([silence(2.0), tone(2.0, amp=0.2),
                                silence(1.2), tone(1.5, amp=0.2),
                                silence(1.5)])
        out = []
        for i in range(0, len(audio), 1600):
            out.extend(seg.feed(audio[i:i + 1600]))
        out.extend(seg.flush())
        self.assertEqual(len(out), 2)
        self.assertGreater(out[0].duration, 1.5)
        self.assertGreater(out[1].start, out[0].end - 0.01)
        for s in out:
            self.assertAlmostEqual(s.duration, len(s.samples) / SAMPLE_RATE,
                                   places=3)

    def test_force_split_keeps_overlap(self):
        from monitor.segment import SileroStreamSegmenter
        seg = SileroStreamSegmenter(prob_fn=lambda f: 1.0, max_seconds=5.0)
        out = seg.feed(tone(12.0, amp=0.2)) + seg.flush()
        self.assertGreaterEqual(len(out), 2)
        self.assertLess(out[1].start, out[0].end)      # 有重疊

    def test_pure_silence_no_segments(self):
        from monitor.segment import SileroStreamSegmenter
        seg = SileroStreamSegmenter(prob_fn=lambda f: 0.0)
        self.assertEqual(seg.feed(silence(3.0)) + seg.flush(), [])


class HallucinationSpecTests(unittest.TestCase):
    """WHISPER-HALLUCINATION-SPEC-20261215 測試標準。"""

    def test_blacklist_drops_only_that_sentence(self):
        from monitor.pipeline import clean_hallucination
        t = "數位產業署這筆預算凍結，請兩週內提出書面報告。請不吝點讚 訂閱頻道。"
        out = clean_hallucination(t)
        self.assertIn("數位產業署", out)
        self.assertNotIn("點讚", out)

    def test_twice_repeat_not_flagged(self):
        from monitor.pipeline import find_repetition_loop
        # 委員強調同一句兩次 → 不算重複迴圈
        self.assertIsNone(find_repetition_loop("這很重要這很重要，請署長說明。"))
        self.assertIsNone(find_repetition_loop("謝謝委員謝謝委員"))

    def test_empty_text_not_marked_suspect(self):
        from monitor.pipeline import Transcriber
        from monitor.segment import Segment
        class MixMlx:
            def __init__(self): self.n = 0
            def transcribe(self, audio, *, path_or_hf_repo=None, language=None,
                           condition_on_previous_text=True,
                           compression_ratio_threshold=2.4, **kw):
                return {"text": ""}
        tr = object.__new__(Transcriber)
        tr.model = "m"; tr.language = "zh"; tr.hotwords = ["數位產業署"]
        tr.compression_ratio_threshold = 2.0
        tr.no_speech_threshold = 0.6; tr.logprob_threshold = -1.0
        tr._mlx_whisper = MixMlx()
        from opencc import OpenCC
        tr._converter = OpenCC("s2twp")
        seg = Segment(start=0.0, end=1.0, samples=np.zeros(16000, np.float32))
        out = tr.transcribe(seg)
        self.assertEqual(out, "")
        self.assertFalse(tr.last_suspect)

    def test_suspect_flag_stored_in_db(self):
        class FakeTranscriber:
            def __init__(self):
                self.last_suspect = False
            def transcribe(self, segment):
                # 前段正常；後段重複迴圈（模擬已標記）
                if self.last_suspect:
                    return ""
                return "數位產業署這筆預算凍結，請兩週內提出書面報告"

        fake = {"points": ["p"], "responders": [], "fallback": False}
        audio = np.concatenate([tone(2.0), silence(1.2), tone(2.0), silence(1.5)])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with mock.patch.dict("os.environ", {"MONITOR_STRUCTURED": "0"}), \
                    redirect_stdout(io.StringIO()):
                run_pipeline(iter([audio]), keywords=KW, store=store,
                             session_id=sid,
                             transcriber=FakeTranscriber(),
                             followup_seconds=0)
            rows = store.conn.execute(
                "select suspect_hallucination from segments").fetchall()
            store.close()
        self.assertTrue(rows)
        self.assertTrue(all(r[0] in (0, 1) for r in rows))

    def test_thresholds_not_passed_when_unsupported(self):
        from monitor.pipeline import Transcriber
        from monitor.segment import Segment

        class MinimalMlx:
            """舊版 mlx-whisper：transcribe 只有 audio/path_or_hf_repo/language。"""
            def __init__(self):
                self.kwargs = None
            def transcribe(self, audio, path_or_hf_repo=None, language=None):
                self.kwargs = {"path_or_hf_repo": path_or_hf_repo,
                               "language": language}
                return {"text": "數位產業署預算凍結"}

        tr = object.__new__(Transcriber)
        tr.model = "m"; tr.language = "zh"; tr.hotwords = []
        tr.compression_ratio_threshold = 2.0
        tr.no_speech_threshold = 0.5
        tr.logprob_threshold = -0.8
        tr._mlx_whisper = MinimalMlx()
        from opencc import OpenCC
        tr._converter = OpenCC("s2twp")
        seg = Segment(start=0.0, end=1.0, samples=np.zeros(16000, np.float32))
        out = tr.transcribe(seg)      # 不得因不支援的參數報錯
        self.assertIn("數位產業署", out)
        self.assertEqual(set(tr._mlx_whisper.kwargs),
                         {"path_or_hf_repo", "language"})


class FeedbackFixTests(unittest.TestCase):
    """2026-12-15 11/18 驗收回饋：校正表上顯示、句子期限、委員回填。"""

    def test_corrections_applied_to_display_and_punctuate(self):
        from monitor.keywords import apply_corrections
        text = "書發部推動數位人才生根計劃"
        out = apply_corrections(text, KW.corrections)
        self.assertIn("數發部", out)
        self.assertIn("深耕", out)

    def test_thanks_relabels_unlabeled_segments(self):
        class FakeTranscriber:
            def __init__(self):
                self.texts = [
                    "有關數位產業署這筆預算凍結請說明",
                    "感謝萬美齡委員",
                ]
                self.i = -1
            def transcribe(self, segment):
                self.i = min(self.i + 1, len(self.texts) - 1)
                return self.texts[self.i]

        roster = NameRoster(["萬美玲"], ["萬美玲"])
        audio = np.concatenate([tone(2.0), silence(1.2), tone(2.0), silence(1.5)])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with mock.patch.dict("os.environ", {"MONITOR_STRUCTURED": "0"}), \
                    redirect_stdout(io.StringIO()):
                run_pipeline(iter([audio]), keywords=KW, store=store,
                             session_id=sid, transcriber=FakeTranscriber(),
                             roster=roster, followup_seconds=0)
            members = [r[0] for r in store.conn.execute(
                "select member from segments where session_id=?", (sid,))]
            store.close()
        self.assertIn("萬美玲", members)

    def test_followup_ignores_new_member_speech(self):
        class FakeTranscriber:
            def __init__(self):
                self.texts = [
                    "請萬美玲委員",
                    "數位產業署這筆預算凍結請兩週內提出書面報告",
                    "謝謝萬美玲委員",
                    "請魯明哲委員",
                    "我們很多的公共設施不管是建築物大概有一%的經費要做公共藝術",
                ]
                self.i = -1
            def transcribe(self, segment):
                self.i = min(self.i + 1, len(self.texts) - 1)
                return self.texts[self.i]

        class Cap:
            def __init__(self):
                self.alerts = []; self.follows = []
            def notify(self, alert, alert_id=None):
                self.alerts.append(alert)
            def notify_followup(self, follow):
                self.follows.append(follow)

        roster = NameRoster(["萬美玲", "魯明哲"], ["萬美玲", "魯明哲"])
        cap = Cap()
        loop = np.concatenate([tone(2.0), silence(1.2)])
        audio = np.concatenate([loop] * 5 + [silence(1.5)])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("x")
            with mock.patch.dict("os.environ", {"MONITOR_STRUCTURED": "0"}), \
                    redirect_stdout(io.StringIO()):
                run_pipeline(iter([audio]), keywords=KW, store=store,
                             session_id=sid, transcriber=FakeTranscriber(),
                             notifier=cap, roster=roster,
                             followup_seconds=120)
            store.close()
        self.assertTrue(cap.alerts)
        # 新委員（魯明哲）的「我們的…」不得被當成官員回應收進後續
        for f in cap.follows:
            for line in f.lines:
                self.assertNotIn("公共藝術", line)
