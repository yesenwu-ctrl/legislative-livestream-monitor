"""三階段規格第 2（摘要文件）與第 3（管考／提醒）階段測試（全 mock/本地）。"""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.storage import Store
from monitor.summary_doc import build_summary_md, generate_summary
from monitor.tracking import (due_reminders, format_reminder_text,
                              parse_deadline, record_reminder,
                              sync_followups)


class DeadlineParseTests(unittest.TestCase):
    def test_parse_deadline(self):
        base = dt.date(2026, 11, 18)
        self.assertEqual(parse_deadline("兩週內", base), dt.date(2026, 12, 2))
        self.assertEqual(parse_deadline("一個月內", base), dt.date(2026, 12, 18))
        self.assertEqual(parse_deadline("3日內", base), dt.date(2026, 11, 21))
        self.assertEqual(parse_deadline("年底", base), dt.date(2026, 12, 31))
        self.assertEqual(parse_deadline("12月31日前", base),
                         dt.date(2026, 12, 31))
        self.assertEqual(parse_deadline("115年12月31日前", base),
                         dt.date(2026, 12, 31))
        self.assertIsNone(parse_deadline("限期", base))
        self.assertIsNone(parse_deadline("", base))


class SummaryDocTests(unittest.TestCase):
    def _store(self):
        store = Store(Path(tempfile.mkdtemp()) / "s.db")
        sid = store.start_session("v", model="m")
        store.add_segment(sid, 0, 10, "a", "yellow")
        store.add_segment(sid, 5300, 5340, "b", "yellow")
        store.add_alert(sid, 2, "yellow", 5318.0, ["電子商務"],
                        ["平台經濟組"], "電商退訂", "https://youtu.be/x?t=5318s",
                        member="許智傑", request="兩週內提出書面報告",
                        deadline="兩週內", summary="【事件】電商退訂爭議\n【問題】…")
        store.add_alert(sid, 1, "yellow", 10.0, ["數位產業署"], [],
                        "介紹", None, member="主席", summary="")
        return store, sid

    def test_summary_md_has_fixed_fields_and_stats(self):
        store, sid = self._store()
        md = build_summary_md(store, sid, "交通委員會 115/11/18",
                              "https://www.youtube.com/watch?v=x",
                              "2026-11-18")
        for field in ("會議名稱：交通委員會 115/11/18", "日期：2026-11-18",
                      "時間：", "YouTube 連結：", "委員：許智傑",
                      "議題：電子商務", "委員要求：兩週內提出書面報告",
                      "期限：兩週內", "委員說明：", "受質詢者回應：",
                      "摘要（系統）：", "應分派組別：平台經濟組",
                      "時間戳連結：https://youtu.be/x?t=5318s",
                      "議題總數：2", "有期限者：1", "待核對處："):
            self.assertIn(field, md)
        self.assertIn("委員：主席", md)
        self.assertIn("委員要求：無", md)      # 缺項寫「無」不留白
        store.close()

    def test_generate_summary_writes_md(self):
        store, sid = self._store()
        out = Path(tempfile.mkdtemp())
        res = generate_summary(store, sid, "會議", out)
        self.assertTrue(Path(res["md"]).exists())
        self.assertEqual(res["topics"], 2)
        store.close()


class TrackingTests(unittest.TestCase):
    def _store(self):
        store = Store(Path(tempfile.mkdtemp()) / "t.db")
        sid = store.start_session("v", model="m")
        store.add_alert(sid, None, "yellow", 100.0, ["電子商務"], ["平台經濟組"],
                        "請兩週內提出書面報告", member="許智傑",
                        request="兩週內提出書面報告", deadline="兩週內",
                        summary="【事件】x")
        return store, sid

    def test_sync_followups_and_reminder_kinds(self):
        store, sid = self._store()
        added = sync_followups(store, sid, dt.date(2026, 11, 18))
        self.assertEqual(added, 1)
        self.assertEqual(sync_followups(store, sid, dt.date(2026, 11, 18)), 0)
        kinds = {}
        for day in (dt.date(2026, 11, 29), dt.date(2026, 12, 2),
                    dt.date(2026, 12, 7)):
            kinds[day.isoformat()] = [r["kind"] for r in due_reminders(store, day)]
        self.assertEqual(kinds["2026-11-29"], ["due_in_3"])
        self.assertEqual(kinds["2026-12-02"], ["due_today"])
        self.assertEqual(kinds["2026-12-07"], ["overdue_weekly"])
        store.close()

    def test_reminder_idempotent(self):
        store, sid = self._store()
        sync_followups(store, sid, dt.date(2026, 11, 18))
        item = due_reminders(store, dt.date(2026, 11, 29))[0]
        self.assertTrue(record_reminder(store, item))
        self.assertFalse(record_reminder(store, item))     # 同日不重複
        self.assertIn("到期前 3 天", format_reminder_text(item))
        store.close()

    def test_reminder_text_fields(self):
        store, sid = self._store()
        sync_followups(store, sid, dt.date(2026, 11, 18))
        item = due_reminders(store, dt.date(2026, 12, 2))[0]
        text = format_reminder_text(item)
        self.assertIn("許智傑", text)
        self.assertIn("2026-12-02", text)
        self.assertIn("平台經濟組", text)
        store.close()


if __name__ == "__main__":
    unittest.main()
