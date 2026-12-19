"""任務 002a：身分鎖定正式路徑＋一人一卡＋角色抑制＋要點/主輔助存 DB。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from monitor.alert_format import (filter_responders, guard_role_reversal,
                                  render_text, rule_responders)
from monitor.committee import IdentityLock, classify_role
from monitor.extract import NameRoster
from monitor.keywords import load_keywords
from monitor.pipeline import run_pipeline
from monitor.storage import Store

ROOT = Path(__file__).resolve().parent.parent
KW = load_keywords(ROOT / "keywords.yaml")


def _roster():
    r = NameRoster(["邱若華", "林俊憲", "許智傑"],
                   ["邱若華", "林俊憲", "許智傑"])
    r.chair = "林俊憲"
    r.chairs = ["邱若華", "林俊憲"]
    r.officials = ["林宜敬", "黃雅萍"]
    r.official_roles = [("數位發展部", "部長", "林宜敬"),
                        ("數位產業署", "副署長", "黃雅萍")]
    return r


class IdentityPriorityTests(unittest.TestCase):
    def test_ivod_over_strip_over_voice(self):
        # 019：姓名條與 IVOD 名單不一致 → 標待核對、不硬標任何一方
        ivod = SimpleNamespace(speaking_at=lambda t: "邱若華",
                               boundary_near=lambda t: False,
                               poll_interval=60)
        strip = SimpleNamespace(
            confirmed_name=lambda t: "許智傑",
            member_at=lambda t: "許智傑")
        lock = IdentityLock(roster=_roster(), ivod=ivod, strip=strip)
        member, note, ev = lock.resolve(30, "林俊憲", "質詢")
        self.assertEqual(member, "待核對（未辨識）")
        self.assertIn("待核對", note)
        self.assertIn("IVOD", note)
        self.assertIn("姓名條", note)
        self.assertTrue(ev["inconsistent"])
        self.assertTrue(ev.get("pending_identity"))

    def test_strip_60s_overrides_voice_without_ivod(self):
        strip = SimpleNamespace(
            confirmed_name=lambda t: "許智傑",
            member_at=lambda t: "許智傑")
        lock = IdentityLock(roster=_roster(), strip=strip)
        member, note, _ = lock.resolve(80, "林俊憲", "質詢")
        self.assertEqual(member, "許智傑")
        self.assertIn("姓名條", note)

    def test_short_strip_signal_does_not_override_voice(self):
        # confirmed_name 空（未達 60 秒）；即使平滑有名字也不得覆寫唱名
        strip = SimpleNamespace(confirmed_name=lambda t: "",
                                member_at=lambda t: "許智傑")
        lock = IdentityLock(roster=_roster(), strip=strip)
        member, note, _ = lock.resolve(20, "林俊憲", "質詢")
        self.assertEqual(member, "林俊憲")

    def test_short_strip_does_not_fill_unknown_voice(self):
        # 010：短暫命中（未達 60 秒一致／≤4 格）不得單獨決定身分；
        # 無 IVOD 或主席唱名佐證 → 保留未辨識並標待核對，不產假卡。
        strip = SimpleNamespace(confirmed_name=lambda t: "",
                                member_at=lambda t: "許智傑",
                                pair_at=lambda t: ("許智傑", "", "", ""))
        lock = IdentityLock(roster=_roster(), strip=strip)
        member, note, ev = lock.resolve(20, "委員（未辨識）", "質詢")
        self.assertEqual(member, "委員（未辨識）")
        self.assertIn("待核對", note)
        self.assertNotIn("補位", note)
        self.assertEqual(ev.get("strip_short"), "許智傑")

    def test_short_strip_conflict_marks_pending_keeps_voice(self):
        strip = SimpleNamespace(confirmed_name=lambda t: "",
                                member_at=lambda t: "許智傑",
                                pair_at=lambda t: ("許智傑", "", "", ""))
        lock = IdentityLock(roster=_roster(), strip=strip)
        member, note, _ = lock.resolve(20, "林俊憲", "質詢")
        self.assertEqual(member, "林俊憲")
        self.assertIn("待核對", note)

    def test_report_phase_never_produces_questioning_card(self):
        # 主席請官員業務報告後，即使段落命中關鍵詞也不得產質詢卡
        r = _roster()
        segments = [
            (0, 4, "首先我們請數位發展部林宜敬部長報告"),
            (5, 9, "本會針對數位產業署與電子商務業務報告如下"),
            (10, 14, "本署已執行電子商務預算凍結相關說明"),
            (20, 24, "現在我們進行詢答，請邱若華委員發言"),
            (30, 34, "謝謝主席，我要請問數位產業署電商退訂困難請說明"),
        ]
        rows = [{"start_sec": s, "end_sec": e, "text": t}
                for s, e, t in segments]
        class Cap:
            def notify(self, alert, alert_id=None):
                pass
            def notify_followup(self, follow):
                pass
        d = tempfile.mkdtemp()
        store = Store(Path(d) / "t.db")
        sid = store.start_session("dev")
        run_pipeline(
            iter([]), keywords=KW, store=store, session_id=sid,
            notifier=Cap(), roster=r, official="林宜敬 部長",
            structured=False, replay_segments=rows, followup_seconds=0)
        alerts = store.conn.execute(
            "SELECT member, start_sec FROM alerts ORDER BY id").fetchall()
        suppressed = store.conn.execute(
            "SELECT reason FROM committee_suppressed").fetchall()
        store.close()
        self.assertEqual(len(alerts), 1, "報告段不得產卡，只留委員質詢卡")
        self.assertEqual(alerts[0][0], "邱若華")
        self.assertGreaterEqual(alerts[0][1], 30)
        self.assertTrue(any("report" in (row[0] or "") for row in suppressed))

    def test_ivod_boundary_does_not_override_alone(self):
        ivod = SimpleNamespace(speaking_at=lambda t: "邱若華",
                               boundary_near=lambda t: True)
        lock = IdentityLock(roster=_roster(), ivod=ivod)
        member, note, _ = lock.resolve(30, "許智傑", "質詢")
        self.assertEqual(member, "許智傑")
        self.assertIn("待核對", note)

    def test_convenor_questioning_is_member_not_chair(self):
        r = _roster()
        # 林俊憲是主席，但由代理主席主持時他本人質詢仍是委員
        self.assertEqual(classify_role("林俊憲", r, is_chair_turn=False),
                         "member")
        self.assertEqual(classify_role("林俊憲", r, is_chair_turn=True),
                         "chair")
        self.assertEqual(classify_role("官員：林宜敬 部長", r), "official")


class RoleReversalGuardTests(unittest.TestCase):
    def test_member_never_responder_and_official_answer_removed(self):
        out = {
            "points": ["委員要求兩週內提出報告",
                       "跟委員報告，本部已經在調查"],
            "responders": [
                {"role": "主要", "name": "邱若華", "title": "委員",
                 "note": "", "points": ["委員質詢"]},
                {"role": "主要", "name": "林宜敬", "title": "部長",
                 "note": "", "points": ["已啟動調查"]},
                {"role": "主要", "name": "黃雅萍", "title": "副署長",
                 "note": "部長請副署長說明", "points": ["第三方檢測"]},
            ],
        }
        r = _roster()
        text = ("[00:20] 是不是請數產署副署長說明一下 "
                "[00:21] 91APP 已找第三方資安公司檢測")
        guard_role_reversal(out, text, officials=r.officials, roster=r,
                            questioner="邱若華", chair="林俊憲",
                            primary_official="林宜敬 部長")
        names = [(x["role"], x["name"]) for x in out["responders"]]
        self.assertEqual(names, [("主要", "林宜敬"), ("輔助", "黃雅萍")])
        self.assertIn("00:20", out["responders"][1]["note"])
        # 部長回答句子不得留在委員質詢重點
        self.assertFalse(any("跟委員報告" in p for p in out["points"]))
        self.assertTrue(any("委員要求" in p for p in out["points"]))

    def test_main_without_response_says_explicitly_and_keeps_aux(self):
        out = {"points": ["委員要求兩週內提出報告", "委員追問執行進度",
                          "委員要求提供書面資料"],
               "responders": [
                   {"role": "主要", "name": "林宜敬", "title": "部長",
                    "note": "", "points": []},
                   {"role": "輔助", "name": "黃雅萍", "title": "副署長",
                    "note": "01:00 原文「請副署長」後接手（規則式）",
                    "points": ["已啟動第三方檢測"]},
               ]}
        r = _roster()
        guard_role_reversal(out, "請林部長說明，請副署長補充",
                            officials=r.officials, roster=r,
                            questioner="邱若華", chair="林俊憲",
                            primary_official="林宜敬 部長")
        self.assertEqual(out["responders"][0]["role"], "主要")
        self.assertIn("主要受質詢人未回應",
                      out["responders"][0]["points"])
        self.assertTrue(any(x["role"] == "輔助" and x["name"] == "黃雅萍"
                            for x in out["responders"]))

    def test_structure_dump_as_primary_response_becomes_explicit_no_response(self):
        out = {"points": ["委員要求說明掃描時程", "委員追問補救方式",
                          "委員要求提供防護軟體"],
               "responders": [
                   {"role": "主要", "name": "林宜敬", "title": "部長",
                    "note": "",
                    "points": ["{'role': '輔助', 'name': '王誠明', 'points': []}。"]},
                   {"role": "輔助", "name": "黃雅萍", "title": "副署長",
                    "note": "01:49:43 原文「請副署長」（規則式）",
                    "points": []},
               ]}
        r = _roster()
        guard_role_reversal(out, "請部長說明，請署長補充",
                            officials=r.officials, roster=r,
                            questioner="邱若華", chair="林俊憲",
                            primary_official="林宜敬 部長")
        self.assertEqual(out["responders"][0]["points"],
                         ["主要受質詢人未回應"])
        self.assertTrue(any(x["role"] == "輔助" and x["name"] == "黃雅萍"
                            for x in out["responders"]))

    def test_placeholder_points_replaced_by_rule_excerpt_marked(self):
        out = {"points": ["委員指出電子商務退訂困難，業者仍自動扣款。",
                          "（原文要點不足）"],
               "responders": [{"role": "主要", "name": "林宜敬",
                               "title": "部長", "note": "",
                               "points": ["（原文要點不足）"]}]}
        r = _roster()
        src = ("委員指出電子商務退訂困難，業者仍自動扣款。"
               "委員要求兩週內提出書面報告。"
               "委員追問境外平臺處理機制。")
        guard_role_reversal(out, src, officials=r.officials, roster=r,
                            questioner="邱若華", chair="林俊憲",
                            primary_official="林宜敬 部長")
        dumped = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("（原文要點不足）", dumped)
        self.assertTrue(3 <= len(out["points"]) <= 5)
        self.assertTrue(out.get("rule_excerpt"))
        self.assertIn("（規則式摘錄）", render_text(out))

    def test_filter_responders_rejects_committee_names(self):
        out = {"points": ["p"], "responders": [
            {"role": "主要", "name": "萬美玲", "title": "委員", "points": ["x"]},
            {"role": "主要", "name": "邱若華", "title": "立委", "points": ["x"]},
            {"role": "主要", "name": "林宜敬", "title": "部長", "points": ["y"]},
        ]}
        filter_responders(out, ["林宜敬"], questioner="邱若華",
                          committee_members=["萬美玲", "邱若華"])
        self.assertEqual([r["name"] for r in out["responders"]], ["林宜敬"])

    def test_rule_responders_finds_aux_handover(self):
        r = _roster()
        text = ("[02:01:06] 據我們了解，是不是請我們數產署副署長說明一下 "
                "[02:01:10] 91APP 自己本身也有找第三方的資安公司來做檢測")
        res = rule_responders(text, r.officials, "萬美玲", roster=r,
                              primary_official="林宜敬 部長")
        roles = {(x["role"], x["name"]): x for x in res}
        self.assertIn(("主要", "林宜敬"), roles)
        self.assertIn(("輔助", "黃雅萍"), roles)
        self.assertIn("02:01:06", roles[("輔助", "黃雅萍")]["note"])
        self.assertIn("副署長", roles[("輔助", "黃雅萍")]["note"])


class OneCardPipelineTests(unittest.TestCase):
    def _run(self, ivod=None):
        r = _roster()
        segments = [
            (0, 4, "現在請邱若華委員發言"),
            (5, 8, "報告事項：數位產業署預算凍結，請議事人員宣讀"),  # 主席程序段
            (10, 14, "謝謝主席，我要請問數位產業署電商退訂困難請說明"),
            (20, 24, "報告委員，本部已經邀集業者說明，請副署長說明"),
            (25, 29, "謝謝委員，91APP 本身已找第三方資安公司檢測"),
            (40, 44, "另外電子商務定型化契約請兩週內提出書面報告"),
            (50, 54, "謝謝邱若華委員"),
        ]
        rows = [{"start_sec": s, "end_sec": e, "text": t}
                for s, e, t in segments]
        captured = []

        class Cap:
            def notify(self, alert, alert_id=None):
                captured.append(alert)

            def notify_followup(self, follow):
                pass

        d = tempfile.mkdtemp()
        store = Store(Path(d) / "t.db")
        sid = store.start_session("dev")
        stats = run_pipeline(
            iter([]), keywords=KW, store=store, session_id=sid,
            notifier=Cap(), roster=r, official="林宜敬 部長",
            structured=False, replay_segments=rows, ivod_client=ivod,
            followup_seconds=0)
        alerts = store.conn.execute(
            "SELECT member, points, responders, start_sec, keywords"
            " FROM alerts ORDER BY id").fetchall()
        suppressed = store.conn.execute(
            "SELECT role, reason FROM committee_suppressed").fetchall()
        turns = store.conn.execute(
            "SELECT member, role, card_id, reason FROM committee_turns"
        ).fetchall()
        store.close()
        return stats, alerts, captured, suppressed, turns

    def test_one_member_one_card_and_db_points_responders(self):
        stats, alerts, captured, suppressed, turns = self._run()
        self.assertEqual(stats["alerts"], 1)
        self.assertEqual(len(alerts), 1)
        member, points, responders, start, kws = alerts[0]
        self.assertEqual(member, "邱若華")
        pts = json.loads(points or "[]")
        resp = json.loads(responders or "[]")
        self.assertTrue(pts, "要點須實際產出並存 DB")
        self.assertTrue(resp, "主要/輔助受質詢人須存 DB")
        roles = {x["role"] for x in resp}
        self.assertIn("主要", roles)
        self.assertEqual(resp[0]["name"], "林宜敬")
        self.assertTrue(any(x["role"] == "輔助" and x["name"] == "黃雅萍"
                            for x in resp))
        # 8 段只出 1 張卡（合併拆卡）；主席程序段有關鍵詞但被抑制
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0][0], "邱若華")
        self.assertTrue(any(role == "chair" for role, _ in suppressed),
                        "主席程序段命中關鍵詞仍不得產卡")
        self.assertNotIn("主席", [a.member for a in captured])

    def test_unknown_segment_inside_active_turn_inherits_member(self):
        # 委員回合中途 ASR 失身分（role=unknown）且非程序句→沿用回合委員，
        # segment 不再記成「委員（未辨識）」。
        r = _roster()
        segments = [
            (0, 4, "現在請邱若華委員發言"),
            (10, 14, "謝謝主席，我要請問數位產業署電商退訂困難請說明"),
            (15, 19, "什麼時候可以完成"),
            (30, 34, "另外電子商務定型化契約請兩週內提出書面報告"),
            (40, 44, "謝謝邱若華委員"),
        ]
        rows = [{"start_sec": s, "end_sec": e, "text": t}
                for s, e, t in segments]
        class Cap:
            def notify(self, alert, alert_id=None):
                pass
            def notify_followup(self, follow):
                pass
        d = tempfile.mkdtemp()
        store = Store(Path(d) / "t.db")
        sid = store.start_session("dev")
        run_pipeline(
            iter([]), keywords=KW, store=store, session_id=sid,
            notifier=Cap(), roster=r, official="林宜敬 部長",
            structured=False, replay_segments=rows, followup_seconds=0)
        unid = store.conn.execute(
            "SELECT COUNT(*) FROM segments WHERE member IS NULL OR member=''"
            " OR member IN ('委員（未辨識）','未辨識')").fetchone()[0]
        members = {row[0] for row in store.conn.execute(
            "SELECT DISTINCT member FROM segments WHERE text LIKE '%什麼時候%'"
        ).fetchall()}
        store.close()
        self.assertEqual(unid, 0)
        self.assertEqual(members, {"邱若華"})

    def test_ivod_priority_overrides_voice_in_pipeline(self):
        ivod = SimpleNamespace(poll_interval=60, poll=lambda t: None,
                               speaking_at=lambda t: "許智傑",
                               boundary_near=lambda t: False)
        stats, alerts, captured, suppressed, turns = self._run(ivod=ivod)
        self.assertEqual(stats["alerts"], 1)
        self.assertEqual(alerts[0][0], "許智傑")
        self.assertEqual(captured[0].member, "許智傑")


class StoreMetricsTest(unittest.TestCase):
    def test_points_responders_columns_migration(self):
        d = tempfile.mkdtemp()
        store = Store(Path(d) / "m.db")
        sid = store.start_session("x")
        aid = store.add_alert(sid, None, "yellow", 1.0, ["數產署"], [], "t",
                              member="邱若華", points=["要點一"],
                              responders=[{"role": "主要", "name": "林宜敬",
                                           "title": "部長", "note": "",
                                           "points": ["回應"]}])
        row = store.conn.execute(
            "SELECT points, responders FROM alerts WHERE id = ?",
            (aid,)).fetchone()
        self.assertEqual(json.loads(row[0]), ["要點一"])
        self.assertEqual(json.loads(row[1])[0]["name"], "林宜敬")
        store.close()


if __name__ == "__main__":
    unittest.main()
