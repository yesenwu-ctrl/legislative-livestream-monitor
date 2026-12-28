"""院會總質詢模式測試（meeting_type=plenary，2026-12-18）。

涵蓋：左右裁切方向、階段守門、弱訊號不單獨觸發、機關名護欄、
備詢者點名解析、字幕仲裁不覆寫 ASR、退回鏈、計時與心跳、卡片版型。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from monitor.plenary import (
    IdentityLock, PlenaryConfig, PlenarySession, ResponderTracker,
    SignalResult, StageGate, SubtitleArbiter, TimingRecorder,
    build_card_text, build_instant_hint, detect_stage, guard_card,
    match_signals, parse_point_names, structure_turn, SOURCE_GLM,
    SOURCE_LOCAL, SOURCE_RULE, _rule_structure,
)

ROOT = Path(__file__).resolve().parent.parent
CFG_PATH = ROOT / "plenary-mode.yaml"


class PlenaryConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = PlenaryConfig.load(CFG_PATH)

    def test_layout_is_reversed_from_committee(self):
        self.assertEqual(self.cfg.raw["layout"]["left_role"], "respondent")
        self.assertEqual(self.cfg.raw["layout"]["right_role"], "legislator")
        # 委員會設定未被改動
        self.assertEqual(self.cfg.crop("left", "committee"),
                         (0.030, 0.18, 0.145, 0.78))
        self.assertEqual(self.cfg.crop("right", "committee"),
                         (0.875, 0.21, 0.985, 0.80))

    def test_official_candidates_include_premier_and_ministers(self):
        names = self.cfg.officials_names
        for n in ("卓榮泰", "鄭麗君", "林宜敬", "陳世凱", "劉世芳"):
            self.assertIn(n, names)
        # 署長級不預設入候選名單
        self.assertNotIn("林俊秀", names)
        self.assertNotIn("黃雅萍", names)

    def test_left_title_map_resolves_surname_strip(self):
        tm = self.cfg.left_title_map()
        self.assertEqual(tm.get("行政院長"), "卓榮泰")
        self.assertEqual(tm.get("交通部長"), "陳世凱")

    def test_no_red_yellow_grading_in_config(self):
        text = CFG_PATH.read_text(encoding="utf-8")
        self.assertNotIn("red_alert", text)
        self.assertNotIn("yellow_alert", text)


class StageGateTests(unittest.TestCase):
    def setUp(self):
        self.cfg = PlenaryConfig.load(CFG_PATH)

    def test_national_forum_and_discussion_do_not_emit_cards(self):
        gate = StageGate(self.cfg)
        gate.update(1.0, visual_text="院會 國是論壇")
        self.assertEqual(gate.current, "national_forum")
        self.assertFalse(gate.cards_allowed()[0])
        gate.update(10.0, visual_text="院會 討論事項")
        self.assertEqual(gate.current, "discussion")
        self.assertFalse(gate.cards_allowed()[0])
        gate.update(20.0, visual_text="院會 行政院長施政報告並備詢")
        self.assertEqual(gate.current, "policy_qa")
        self.assertTrue(gate.cards_allowed()[0])
        ok, _ = gate.update(30.0, speech_text="現在休息")
        # 休息：不發卡、不觸發
        self.assertEqual(gate.current, "recess")
        self.assertFalse(gate.cards_allowed()[0])
        self.assertFalse(gate.listening())

    def test_uncertain_stage_degrades_and_records(self):
        gate = StageGate(self.cfg)
        gate.update(1.0, visual_text="院會 國是論壇")
        ev, notice = gate.update(2.0, visual_text="國是論壇 討論事項")
        self.assertEqual(gate.current, "unknown")
        self.assertFalse(gate.cards_allowed()[0])
        self.assertIn("待核對", notice)
        self.assertTrue(gate.degraded_notes)

    def test_farewell_wins_over_discussion_quote(self):
        gate = StageGate(self.cfg)
        gate.update(1.0, speech_text="黨團協商結論：討論事項與臨別感言發表")
        self.assertEqual(gate.current, "farewell")
        self.assertFalse(gate.cards_allowed()[0])
        self.assertIn("臨別感言", gate.history[-1].notice)

    def test_schedule_fallback_10am_from_recess(self):
        import datetime
        gate = StageGate(self.cfg)
        gate.current = "recess"
        wall = datetime.datetime(2026, 12, 18, 10, 0, 30).timestamp()
        ev, notice = gate.update(5.0, wall=wall)
        self.assertEqual(gate.current, "policy_qa")
        self.assertIn("議程表", notice)

    def test_stage_transition_notice_has_start_and_end(self):
        gate = StageGate(self.cfg)
        gate.update(1.0, visual_text="國是論壇")
        ev, notice = gate.update(3600.0, visual_text="施政報告繼續質詢")
        self.assertEqual(ev.stage, "policy_qa")
        self.assertIn("國是論壇結束", notice)
        self.assertIn("施政質詢開始", notice)


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.cfg = PlenaryConfig.load(CFG_PATH)

    def test_weak_signal_alone_does_not_trigger_instant(self):
        sig = match_signals("我們今天談 AI 的發展與教育", self.cfg)
        self.assertIn("AI", sig.weak)
        self.assertFalse(sig.instant)
        self.assertEqual(sig.strong, [])
        self.assertIn("AI", sig.unescalated)

    def test_strong_signal_triggers_instant(self):
        sig = match_signals("請數位發展部林宜敬部長說明", self.cfg)
        self.assertTrue(sig.instant)
        self.assertTrue(any("數位發展部" in s for s in sig.strong))

    def test_weak_with_digital_context_escalates(self):
        sig = match_signals("數位發展部應該處理 AI 詐騙廣告下架", self.cfg)
        self.assertTrue(sig.instant)
        self.assertIn("AI", sig.escalated)

    def test_expanded_weak_words(self):
        for w in ("Meta 停權", "數位通訊傳播法", "eSIM", "個資外洩", "爬蟲"):
            sig = match_signals(f"今天討論{w}的問題", self.cfg)
            self.assertTrue(sig.weak, w)


class GuardTests(unittest.TestCase):
    def test_agency_name_without_source_anchor_removed_and_marked(self):
        card = {
            "topics": [{"title": "AI 議題", "agency": "數位產業署",
                        "points": ["數位產業署應提出報告"]}],
            "responders": [], "commitments": [],
        }
        out = guard_card(card, "今天討論 AI 議題與交通建設", [])
        content = json.dumps(out["topics"], ensure_ascii=False)
        self.assertNotIn("數位產業署", content)
        self.assertTrue(any("無原文錨點" in m for m in out["marks"]))

    def test_digital_ministry_kept_when_strong_anchor(self):
        src = "請數位發展部林宜敬部長說明 AI 詐騙下架時效"
        card = {
            "topics": [{"title": "AI 詐騙", "agency": "數位發展部",
                        "points": ["要求數位發展部三個月內檢討"]}],
            "responders": [], "commitments": ["三個月內檢討"],
        }
        sig = match_signals(src, cfg := PlenaryConfig.load(CFG_PATH))
        out = guard_card(card, src, sig.strong)
        self.assertIn("數位發展部", json.dumps(out, ensure_ascii=False))
        self.assertIn("3個月內檢討", out["commitments"])

    def test_number_not_in_source_marks_whole_card(self):
        src = "請部長說明 AI 詐騙下架時效"
        card = {"topics": [{"title": "AI", "points": ["要求 99 小時內完成"]}],
                "responders": [], "commitments": ["99 小時內完成"]}
        out = guard_card(card, src, [])
        self.assertTrue(out["number_missing"])
        self.assertTrue(any("數字無原文依據" in m for m in out["marks"]))


class IdentityResponderTests(unittest.TestCase):
    def setUp(self):
        self.cfg = PlenaryConfig.load(CFG_PATH)

    def test_identity_priority_ivod_over_strip_over_voice(self):
        lock = IdentityLock()
        name, ev = lock.resolve(10, voice_member="羅廷瑋",
                                strip_confirmed="陳雪生",
                                ivod_speaking="陳雪生")
        self.assertEqual(name, "陳雪生")
        self.assertIn("IVOD", ev)
        # 019 規則：IVOD 與姓名條不一致時不硬標（待核對）
        name_conflict, ev_conflict = lock.resolve(
            11, voice_member="羅廷瑋", strip_confirmed="邱鎮軍",
            ivod_speaking="陳雪生")
        self.assertEqual(name_conflict, "委員（未辨識）")
        self.assertIn("待核對", ev_conflict)
        lock2 = IdentityLock()
        name, _ = lock2.resolve(10, voice_member="羅廷瑋",
                                strip_confirmed="邱鎮軍")
        self.assertEqual(name, "邱鎮軍")
        lock3 = IdentityLock()
        name, _ = lock3.resolve(10, voice_member="羅廷瑋")
        self.assertEqual(name, "羅廷瑋")

    def test_point_name_parsing_opening_roll_call(self):
        items = parse_point_names("請卓院長、數位部林部長、交通部陳部長", self.cfg)
        names = {x["name"] for x in items}
        self.assertEqual(names, {"卓榮泰", "林宜敬", "陳世凱"})

    def test_responder_main_minister_aux_premier_with_handover(self):
        tr = ResponderTracker(self.cfg)
        tr.preload("請卓院長、數位部林部長、交通部陳部長", 5)
        tr.observe_content("跟委員報告，數位發展部會處理", 10)
        tr.observe_content("委員追問跨部會協調，請卓院長說明", 20)
        roles = tr.responder_roles(["數位發展部"])
        by_name = {r["name"]: r for r in roles}
        self.assertEqual(by_name["林宜敬"]["role"], "主要")
        self.assertEqual(by_name["卓榮泰"]["role"], "輔助")
        self.assertTrue(by_name["卓榮泰"]["reason"])
        self.assertIsNotNone(by_name["卓榮泰"]["t"])

    def test_director_general_not_preset_but_marked_when_seen(self):
        tr = ResponderTracker(self.cfg)
        self.assertEqual(tr.candidates, [])
        item = tr.observe_left_strip("林俊秀", 30)
        self.assertIsNotNone(item)
        self.assertEqual(item["agency"], "數位產業署")
        self.assertTrue(tr.candidates[0]["marked"])


class SubtitleAndCardTests(unittest.TestCase):
    def setUp(self):
        self.cfg = PlenaryConfig.load(CFG_PATH)

    def test_subtitle_mismatch_marks_without_overwriting_asr(self):
        arb = SubtitleArbiter(self.cfg)
        res = arb.compare("下架需要 3 小時", "下架需要 5 小時")
        self.assertTrue(any("3小時" in m or "5小時" in m
                            for m in res["mismatches"]))
        self.assertEqual(res["asr_text"], "下架需要 3 小時")
        self.assertEqual(res["subtitle_text"], "下架需要 5 小時")
        ok = arb.compare("下架需要 3 小時", "下架需要 3 小時")
        self.assertEqual(ok["confidence_delta"], 1)

    def test_card_format_fields_and_no_grading(self):
        card = {
            "member": "陳雪生", "party": "中國國民黨",
            "start_sec": 300, "end_sec": 900,
            "relation": "直接相關", "stage": "policy_qa",
            "topics": [{"title": "AI 詐騙廣告", "agency": "數位發展部",
                        "points": ["指出下架需 3 小時，要求縮短至 1 小時"]}],
            "responders": [{"role": "主要", "name": "林宜敬", "title": "部長",
                            "handover_time": "00:06:00",
                            "handover_reason": "委員點名",
                            "points": ["說明現行通報流程"]}],
            "commitments": ["無"], "assignment": "平台經濟組",
            "marks": [], "end_wall": 1766000000.0,
        }
        text = build_card_text(card, source_label=SOURCE_GLM,
                               include_internal=True, sent_wall=1766000010.0)
        self.assertIn("【院會總質詢】陳雪生委員（中國國民黨）", text)
        self.assertIn("與本署關係：直接相關", text)
        self.assertIn("議題一：AI 詐騙廣告（數位發展部）", text)
        self.assertIn("主要 部長林宜敬（00:06:00，委員點名）", text)
        self.assertIn("承諾與期限：無", text)
        self.assertIn("應分派：平台經濟組", text)
        self.assertIn("來源：Breeze ASR＋GLM-5.3", text)
        self.assertNotIn("紅", text)
        self.assertNotIn("黃", text)

    def test_public_version_hides_internal_assignment(self):
        card = {"member": "陳雪生", "party": "待核對", "start_sec": 1,
                "end_sec": 2, "relation": "直接相關",
                "topics": [{"title": "x", "points": ["y"]}],
                "responders": [], "commitments": [], "assignment": "平台經濟組"}
        pub = build_card_text(card, include_internal=False)
        self.assertNotIn("應分派", pub)
        full = build_card_text(card, include_internal=True)
        self.assertIn("應分派", full)

    def test_instant_hint_format(self):
        hint = build_instant_hint(
            {"member": "邱鎮軍"}, SignalResult(strong=["數位發展部"]),
            "AI 詐騙廣告", 5025, 1766000000.0, sentence="點名數位發展部")
        self.assertIn("【院會即時】", hint)
        self.assertIn("邱鎮軍委員", hint)
        self.assertIn("模式 院會總質詢", hint)
        self.assertIn("完整卡輪末送出", hint)


class SessionFlowTests(unittest.TestCase):
    def setUp(self):
        self.cfg = PlenaryConfig.load(CFG_PATH)
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.sent = []

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_filter_sends_weak_but_non_policy_stage_never_sends(self):
        s = PlenarySession(self.cfg, gchat_send=self.sent.append,
                           out_dir=self.out, no_filter=True,
                           enable_llm=False)
        s.stage_gate.current = "policy_qa"
        s.feed_segment(10, 12, "今天討論 AI 與電商", voice_member="陳雪生",
                       strip_confirmed="陳雪生")
        self.assertTrue(any("【院會即時】" in x for x in self.sent))
        # 國是論壇：不發卡
        sent_before = len(self.sent)
        s2 = PlenarySession(self.cfg, gchat_send=self.sent.append,
                            out_dir=self.out / "nf", no_filter=True,
                            enable_llm=False)
        s2.stage_gate.current = "national_forum"
        s2.feed_segment(10, 12, "數位發展部林宜敬部長，AI 詐騙",
                        voice_member="陳雪生")
        self.assertEqual(len(self.sent), sent_before)

    def test_default_filter_weak_alone_no_instant_hint(self):
        s = PlenarySession(self.cfg, gchat_send=self.sent.append,
                           out_dir=self.out, no_filter=False,
                           enable_llm=False)
        s.stage_gate.current = "policy_qa"
        s.feed_segment(10, 12, "今天討論 AI 與電商", voice_member="陳雪生")
        self.assertFalse(any("【院會即時】" in x for x in self.sent))

    def test_round_end_emits_card_and_timing_and_flush_outputs(self):
        s = PlenarySession(self.cfg, gchat_send=self.sent.append,
                           out_dir=self.out, no_filter=True,
                           enable_llm=False)
        s.stage_gate.current = "policy_qa"
        s.feed_segment(100, 105,
                       "請卓院長、數位部林部長、交通部陳部長。"
                       "數位發展部林宜敬部長，AI 詐騙下架要多久？",
                       voice_member="陳雪生", strip_confirmed="陳雪生")
        s.feed_segment(120, 125, "謝謝委員，跟委員報告，我們三個月內檢討。",
                       voice_member="陳雪生", strip_confirmed="陳雪生")
        s.flush()
        cards = [c for c in s.card_log if c.get("kind") == "round_card"]
        self.assertTrue(cards)
        text = cards[0]["text"]
        self.assertIn("【院會總質詢】", text)
        self.assertIn("來源：Breeze ASR＋", text)
        self.assertTrue((self.out / "timing.csv").exists())
        self.assertTrue((self.out / "heartbeat.log").exists())
        self.assertTrue((self.out / "cards.md").exists())
        stats = s.timing.stats()
        self.assertTrue(any("round_card" in k for k in stats))

    def test_heartbeat_line_format(self):
        s = PlenarySession(self.cfg, out_dir=self.out, enable_llm=False)
        s.stage_gate.current = "policy_qa"
        s.heartbeat(1000.0, force=True)
        line = (self.out / "heartbeat.log").read_text(encoding="utf-8")
        self.assertIn("stage=policy_qa", line)
        self.assertIn("asr_segments=", line)
        self.assertIn("cards_sent=", line)

    def test_fallback_chain_glm_to_local_to_rule(self):
        calls = []
        def bad(prompt):
            calls.append("glm")
            return None
        def local(prompt):
            calls.append("local")
            return {"topics": [{"title": "t", "points": ["p"]}],
                    "responders": [], "commitments": []}
        data, source = structure_turn(
            "數位發展部 AI", self.cfg, [], "直接相關", SignalResult(),
            call_glm=bad, call_ollama=local)
        self.assertEqual(calls, ["glm", "local"])
        self.assertEqual(source, SOURCE_LOCAL)
        data2, src2 = structure_turn(
            "數位發展部 AI", self.cfg, [], "直接相關", SignalResult(),
            call_glm=bad, call_ollama=lambda p: None)
        self.assertEqual(src2, SOURCE_RULE)
        self.assertTrue(data2["topics"])


class OcrOrientationTests(unittest.TestCase):
    def test_plenary_crop_reads_left_as_official_right_as_legislator(self):
        from unittest import mock
        from PIL import Image
        from monitor.name_strip import ocr_strip_frame
        cfg = PlenaryConfig.load(CFG_PATH)
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "f.png"
            Image.new("RGB", (640, 360), (20, 20, 20)).save(img)
            def fake_ocr(path, lang="chi_tra", psm=7):
                # 依裁切框位置回傳不同文字（左邊備詢者、右邊委員）
                # 用檔名無法分辨，改由呼叫序：1=left,2=right,3=wall
                fake_ocr.seq += 1
                return {1: "行政院長 卓榮泰", 2: "立法委員 陳雪生（國）",
                        3: ""}.get(fake_ocr.seq, "")
            fake_ocr.seq = 0
            with mock.patch("monitor.screen_id._ocr", side_effect=fake_ocr):
                sig = ocr_strip_frame(
                    img, [], [], left_box=cfg.crop("left"),
                    right_box=cfg.crop("right"),
                    left_names=cfg.officials_names,
                    right_names=["陳雪生", "邱鎮軍"],
                    left_title_map=cfg.left_title_map())
            self.assertEqual(sig.left, "卓榮泰")
            self.assertEqual(sig.right, "陳雪生")


if __name__ == "__main__":
    unittest.main()
