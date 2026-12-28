"""014 通用修法：輪次邊界、未知段保留、姓名條互補、同人多卡合併、摘要對應。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from monitor.alert_format import merge_same_member_cards
from monitor.committee import IdentityLock
from monitor.extract import NameRoster
from monitor.keywords import apply_corrections, load_keywords
from monitor.pipeline import (_looks_like_member_call_boundary,
                              _screen_note_for_card, run_pipeline)
from monitor.storage import Store
from monitor.turn_summary import update_alert_summaries

ROOT = Path(__file__).resolve().parent.parent
KW = load_keywords(ROOT / "keywords.yaml")


def _roster():
    r = NameRoster(["邱若華", "許智傑", "林俊憲"], ["邱若華", "許智傑", "林俊憲"])
    r.chair = "林俊憲"
    r.officials = ["林宜敬"]
    r.official_roles = [("數位發展部", "部長", "林宜敬")]
    return r


class _Cap:
    def __init__(self):
        self.alerts = []

    def notify(self, alert, alert_id=None):
        self.alerts.append(alert)

    def notify_followup(self, follow):
        pass


def _run(segments, *, roster=None, structured=False, chair="林俊憲"):
    rows = [{"start_sec": s, "end_sec": e, "text": t}
            for s, e, t in segments]
    d = tempfile.mkdtemp()
    store = Store(Path(d) / "t.db")
    sid = store.start_session("test")
    cap = _Cap()
    stats = run_pipeline(
        iter([]), keywords=KW, store=store, session_id=sid,
        notifier=cap, roster=roster or _roster(), official="林宜敬 部長",
        structured=structured, replay_segments=rows, followup_seconds=0)
    return store, sid, cap, stats


class StripComplementTests(unittest.TestCase):
    def test_short_strip_multi_read_fills_only_with_three_reads(self):
        strip = SimpleNamespace(
            confirmed_name=lambda t: "",
            member_at=lambda t: "許智傑",
            pair_at=lambda t: ("許智傑", "", "", ""),
            name_count=lambda t, n: 3)
        lock = IdentityLock(roster=_roster(), strip=strip)
        member, note, ev = lock.resolve(20, "委員（未辨識）", "質詢")
        self.assertEqual(member, "許智傑")
        self.assertIn("待核對", note)
        self.assertTrue(ev.get("strip_short_fill"))

        strip_short = SimpleNamespace(
            confirmed_name=lambda t: "",
            member_at=lambda t: "許智傑",
            pair_at=lambda t: ("許智傑", "", "", ""),
            name_count=lambda t, n: 2)
        lock2 = IdentityLock(roster=_roster(), strip=strip_short)
        member2, note2, _ = lock2.resolve(20, "委員（未辨識）", "質詢")
        self.assertNotEqual(member2, "許智傑")
        self.assertIn("待核對", note2)

    def test_transient_strip_noise_not_on_confirmed_card(self):
        note = "【待核對】短暫姓名條與唱名不一致：唱名=邱若華／姓名條=許智傑"
        self.assertEqual(
            _screen_note_for_card(note, {}, "邱若華"), "")
        self.assertIn("待核對", _screen_note_for_card(
            note, {"strip_short_fill": True}, "許智傑"))

    def test_generic_agency_corrections(self):
        fixed = apply_corrections("委員指出速發布與數位部低軌衛星", KW.corrections)
        self.assertIn("數發部", fixed)
        self.assertIn("數位發展部", fixed)


class TurnBoundaryTests(unittest.TestCase):
    def test_unresolved_chair_call_is_boundary(self):
        self.assertTrue(_looks_like_member_call_boundary(
            "再請我們陳會員委員諮詢"))
        self.assertFalse(_looks_like_member_call_boundary(
            "本席要請問部長這個預算怎麼編"))

    def test_unresolved_call_does_not_inherit_previous_member_text(self):
        segments = [
            (0, 4, "現在請邱若華委員發言"),
            (10, 14, "謝謝主席我要請問數位產業署電商退訂困難請說明"),
            (20, 24, "再請我們陳會員委員諮詢"),
            (26, 30, "部長好我想請問偏鄉通訊預算怎麼編列"),
        ]
        store, sid, cap, _stats = _run(segments)
        alerts = store.conn.execute(
            "SELECT member, text FROM alerts ORDER BY id").fetchall()
        segs = store.conn.execute(
            "SELECT member, text FROM segments ORDER BY start_sec").fetchall()
        store.close()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], "邱若華")
        self.assertNotIn("偏鄉通訊", alerts[0][1])
        later = [m for m, t in segs if "偏鄉通訊" in t]
        self.assertTrue(later)
        self.assertNotEqual(later[0], "邱若華")

    def test_long_unknown_segments_retained_pending_not_dropped(self):
        segments = [
            (0, 4, "謝謝邱若華委員"),
            (10, 14, "這是一段沒有身分標記的未知段落甲"),
            (25, 29, "這是一段沒有身分標記的未知段落乙"),
            (40, 44, "這是一段沒有身分標記的未知段落丙"),
            (55, 59, "這是一段沒有身分標記的未知段落丁"),
            (70, 74, "這是一段沒有身分標記的未知段落戊"),
        ]
        store, sid, _cap, _stats = _run(segments)
        segs = store.conn.execute(
            "SELECT member, text FROM segments WHERE text LIKE '%未知段落%'"
            " ORDER BY start_sec").fetchall()
        turns = store.conn.execute(
            "SELECT member, role, reason, start_sec, end_sec"
            " FROM committee_turns WHERE reason LIKE '%pending_review%'"
            " ORDER BY start_sec").fetchall()
        store.close()
        self.assertEqual(len(segs), 5, "未知段不得整段丟棄")
        self.assertTrue(all(m and "待核對" in m for m, _ in segs))
        self.assertTrue(turns, "長未知段須記待核對輪次")
        self.assertGreaterEqual(turns[0][4] - turns[0][3], 45.0)


class FallbackAndMergeTests(unittest.TestCase):
    def test_official_cue_fallback_creates_card_without_keyword(self):
        segments = [
            (0, 4, "現在請邱若華委員發言"),
            (10, 14, "部長好我想請問資安預算編列不足要如何改善呢"),
            (20, 24, "現在請許智傑委員發言"),
            (30, 34, "謝謝主席本席要請問工程會主委採購法修法進度如何"),
        ]
        store, sid, _cap, _stats = _run(segments)
        alerts = store.conn.execute(
            "SELECT member, source, reason FROM alerts ORDER BY id").fetchall()
        store.close()
        self.assertEqual([a[0] for a in alerts], ["邱若華"])
        self.assertEqual(alerts[0][1], "fallback_context")
        self.assertIn("上下文保留", alerts[0][2])

    def test_same_member_multiple_cards_merge_without_cross_content(self):
        cards = [
            {"id": 1, "member": "邱若華", "start_sec": 10,
             "keywords": ["數位產業署"], "divisions": [],
             "text": "甲段電商退訂困難", "summary": "摘要一【待核對】短暫雜訊",
             "points": ["委員指出電商退訂困難，要求兩週內提出書面報告。",
                        "委員要求說明定型化契約修法進度，並提供書面資料。"],
             "responders": [{"role": "主要", "name": "林宜敬", "title": "部長",
                             "note": "", "points": ["部長表示已邀集業者說明。"]}],
             "request": "兩週內提出書面報告", "deadline": "兩週內"},
            {"id": 2, "member": "邱若華", "start_sec": 1000,
             "keywords": ["電子商務"], "divisions": ["平台經濟組"],
             "text": "乙段第三方支付查核不足", "summary": "摘要二",
             "points": ["委員質疑第三方支付查核家數不足，要求加強驗證。"],
             "responders": []},
        ]
        merged = merge_same_member_cards(cards)
        self.assertEqual(merged["text"], "甲段電商退訂困難\n乙段第三方支付查核不足")
        self.assertTrue(3 <= len(merged["points"]) <= 5)
        self.assertNotIn("摘要一", merged["summary"])
        self.assertEqual(merged["responders"][0]["name"], "林宜敬")
        self.assertTrue(merged.get("merged_ids") == [1, 2])

    def test_pipeline_merges_same_member_cards_to_one(self):
        segments = [
            (0, 4, "現在請邱若華委員發言"),
            (10, 14, "謝謝主席我要請問數位產業署電商退訂困難請兩週內提出書面報告"),
            (20, 24, "現在請許智傑委員發言"),
            (30, 34, "謝謝主席我要請問數位產業署91APP資安防護與補助執行率"),
            (40, 44, "現在請邱若華委員發言"),
            (50, 54, "謝謝主席我要追問第三方支付的查核與定型化契約進度"),
        ]
        store, sid, _cap, _stats = _run(segments)
        alerts = store.conn.execute(
            "SELECT id, member, text, points, summary FROM alerts ORDER BY start_sec"
        ).fetchall()
        store.close()
        self.assertEqual({a[1] for a in alerts}, {"邱若華", "許智傑"})
        q = [a for a in alerts if a[1] == "邱若華"][0]
        self.assertIn("退訂", q[2])
        self.assertIn("第三方支付", q[2])
        self.assertNotIn("91APP", q[2])
        self.assertNotIn("91APP", q[4])


class StripChangeTurnBoundaryTests(unittest.TestCase):
    def test_confirmed_strip_change_splits_turn_without_chair_rollcall(self):
        strip = SimpleNamespace(
            confirmed_name=lambda t: "邱若華" if t < 30 else "許智傑",
            member_at=lambda t: "邱若華" if t < 30 else "許智傑",
            pair_at=lambda t: ("邱若華" if t < 30 else "許智傑", "",
                               "邱若華" if t < 30 else "許智傑", ""),
            boundary_near=lambda t: t >= 30,
            name_count=lambda t, n: 16,
            advance_to=lambda t: None)
        rows = [
            {"start_sec": 0, "end_sec": 4, "text": "現在請邱若華委員發言"},
            {"start_sec": 10, "end_sec": 14,
             "text": "謝謝主席我要請問數位產業署電商退訂困難請說明"},
            {"start_sec": 30, "end_sec": 34,
             "text": "部長好我想請問數位產業署第三方支付查核進度"},
        ]
        d = tempfile.mkdtemp()
        store = Store(Path(d) / "s.db")
        sid = store.start_session("t")
        cap = _Cap()
        run_pipeline(
            iter([]), keywords=KW, store=store, session_id=sid, notifier=cap,
            roster=_roster(), official="林宜敬 部長", structured=False,
            screen_tracker=strip, replay_segments=rows, followup_seconds=0)
        alerts = store.conn.execute(
            "SELECT member, text FROM alerts ORDER BY start_sec").fetchall()
        store.close()
        self.assertEqual([a[0] for a in alerts], ["邱若華", "許智傑"])
        self.assertIn("退訂", alerts[0][1])
        self.assertIn("第三方支付", alerts[1][1])


class LongTurnSingleNotificationTests(unittest.TestCase):
    def test_same_member_interrupted_then_resumes_merges_to_one_notification(self):
        segments = [
            (0, 4, "現在請邱若華委員發言"),
            (10, 14, "謝謝主席我要請問數位產業署電商退訂困難請說明"),
            (20, 24, "現在請許智傑委員發言"),
            (25, 29, "謝謝主席本席先確認程序問題"),
            (40, 44, "現在請邱若華委員發言"),
            (50, 54, "謝謝主席我要追問數位產業署第三方支付查核進度"),
        ]
        store, sid, cap, _stats = _run(segments)
        rows = store.conn.execute(
            "SELECT member, text FROM alerts ORDER BY id").fetchall()
        store.close()
        members = [m for m, _t in rows]
        self.assertEqual(members.count("邱若華"), 1, rows)
        self.assertEqual(sum(1 for a in cap.alerts if a.member == "邱若華"), 1)
        q = [t for m, t in rows if m == "邱若華"][0]
        self.assertIn("退訂", q)
        self.assertIn("第三方支付", q)


class SummaryOwnTextTests(unittest.TestCase):
    def test_update_alert_summaries_uses_card_own_text(self):
        d = tempfile.mkdtemp()
        store = Store(Path(d) / "s.db")
        sid = store.start_session("t")
        sid_seg = store.add_segment(sid, 10, 14, "OTHER_TURN_TEXT", "yellow",
                                    member="許智傑")
        store.add_alert(sid, sid_seg, "yellow", 10, ["數位產業署"], [],
                        "CARD_OWN_TEXT", member="邱若華")
        captured = {}

        def fake_summarize(turn, keywords=None):
            captured["text"] = turn.get("text") or ""
            return "OK"

        with patch("monitor.turn_summary.summarize_turn",
                   side_effect=fake_summarize):
            update_alert_summaries(store, sid)
        store.close()
        self.assertIn("CARD_OWN_TEXT", captured["text"])
        self.assertNotIn("OTHER_TURN_TEXT", captured["text"])


if __name__ == "__main__":
    unittest.main()
