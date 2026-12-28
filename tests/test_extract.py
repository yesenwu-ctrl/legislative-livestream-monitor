"""規則式欄位抽取測試（委員 / 要求 / 期限）與名冊校正（v6）。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.extract import (NameRoster, SpeakerTracker, extract_deadline,
                             extract_fields, extract_request)
from monitor.keywords import load_keywords
from monitor.pipeline import run_text_file
from monitor.storage import Store

ROOT = Path(__file__).resolve().parent.parent
KW = load_keywords(ROOT / "keywords.yaml")


class DeadlineTests(unittest.TestCase):
    def test_relative_deadlines(self):
        cases = {
            "請兩週內提出書面報告": "兩週內",
            "一個月內回覆": "一個月內",
            "三日內說明": "三日內",
            "10天內提出": "10天內",
            "今年年底前完成": "年底",
            "本會期結束前提出": "會期",
            "12月31日前送達": "12月31日前",
            "115年12月31日前": "115年12月31日前",
            "限期提出報告": "限期提出",
        }
        for text, expected in cases.items():
            self.assertIn(expected, extract_deadline(text), text)

    def test_deadline_with_zhi(self):
        self.assertEqual(extract_deadline("請在三個月之內提出書面報告"), "三個月之內")
        self.assertEqual(extract_deadline("一個月之內回覆"), "一個月之內")

    def test_deadline_weekday_and_clock(self):
        self.assertEqual(
            extract_deadline("委員提案請於12月21日下午5點前截止收件"),
            "12月21日下午5點前")
        self.assertEqual(
            extract_deadline("我想給你一個禮拜的時間你去了解一下"), "一個禮拜")

    def test_no_deadline(self):
        self.assertEqual(extract_deadline("這個計畫的重點是什麼"), "")
        self.assertEqual(extract_deadline(""), "")


class RequestTests(unittest.TestCase):
    def test_picks_demand_sentence(self):
        text = ("這聽起來不錯，但是我們希望委員支持。"
                "請數產署兩週內提出書面報告。"
                "另外今天天氣很好。")
        self.assertIn("提出書面報告", extract_request(text))

    def test_picks_freeze_sentence(self):
        self.assertIn("預算凍結", extract_request("數產署這筆預算凍結，請提書面報告"))

    def test_no_demand(self):
        self.assertEqual(extract_request("今天天氣很好，我們休息十分鐘"), "")

    def test_truncates(self):
        long_text = "要求" + "說明" * 60
        self.assertLessEqual(len(extract_request(long_text)), 63)


class RosterTests(unittest.TestCase):
    def setUp(self):
        self.roster = NameRoster(
            all_members=["萬美玲", "洪孟楷", "徐富癸", "許智傑", "李昆澤",
                         "賴士葆", "黃健豪", "洪毓祥", "林倩綺", "陳素月",
                         "陳清龍", "李坤城"],
            committee_members=["萬美玲", "洪孟楷", "徐富癸", "許智傑", "李昆澤",
                               "黃健豪", "陳素月", "陳清龍"])

    def test_exact_name_unchanged(self):
        self.assertEqual(self.roster.correct("萬美玲"), "萬美玲")

    def test_committee_member_corrected(self):
        self.assertEqual(self.roster.correct("萬美林"), "萬美玲")
        self.assertEqual(self.roster.correct("徐務鬼"), "徐富癸")
        # P0-2：李坤哲不得校正為李坤城（非本會）；拼音優先→李昆澤
        self.assertEqual(self.roster.correct("李坤哲"), "李昆澤")
        self.assertNotEqual(self.roster.correct("李坤哲"), "李坤城")

    def test_non_committee_member_falls_back_to_all(self):
        self.assertEqual(self.roster.correct("賴士堡"), "賴士葆")
        self.assertEqual(self.roster.correct("林倩琪"), "林倩綺")

    def test_p0_2_phonetic_cases(self):
        roster = NameRoster.load(ROOT / "legislators.yaml", "交通委員會")
        for raw, expected in (("李坤哲", "李昆澤"), ("萬美林", "萬美玲"),
                              ("洪夢凱", "洪孟楷"), ("徐務鬼", "徐富癸"),
                              ("洪玉祥", "洪毓祥"), ("油耗", "游顥"),
                              ("黃亞萍", "黃雅萍"), ("陳慶榮", "陳清龍")):
            self.assertEqual(roster.correct(raw), expected, raw)

    def test_ambiguous_keeps_raw(self):
        # 陳慶榮與陳清龍同音（r/l 混同）→ 唯一候選，校正為陳清龍
        self.assertEqual(self.roster.correct("陳慶榮"), "陳清龍")
        # 真的無法對應（不在名冊）→ 回空字
        self.assertEqual(self.roster.correct("張三豐"), "")

    def test_unknown_name_kept(self):
        self.assertEqual(self.roster.correct("尤號"), "")   # 此測試名冊無同音候選
        self.assertEqual(self.roster.correct(""), "")

    def test_load_yaml(self):
        roster = NameRoster.load(ROOT / "legislators.yaml", committee="交通委員會")
        self.assertGreater(len(roster.all_members), 100)
        self.assertIn("萬美玲", roster.committee_members)


class SpeakerTrackerTests(unittest.TestCase):
    def test_tracks_chair_announcement(self):
        roster = NameRoster(["萬美玲"], ["萬美玲"])
        tracker = SpeakerTracker(roster)
        self.assertEqual(tracker.update("現在我們請登記第一位委員"), "主席")
        # 唱名那段是主席（不再誤掛成委員）
        self.assertEqual(tracker.update("萬美林委員發言"), "主席")
        # 之後的委員發言段落歸屬該委員（名冊校正）
        self.assertEqual(tracker.update("請數產署說明"), "萬美玲")

    def test_thanks_clears_member(self):
        roster = NameRoster(["洪孟楷"], ["洪孟楷"])
        tracker = SpeakerTracker(roster)
        self.assertEqual(tracker.update("洪夢凱委員發言"), "主席")
        self.assertEqual(tracker.update("請署長說明"), "洪孟楷")
        self.assertEqual(tracker.update("謝謝洪孟楷委員"), "主席")
        # 致謝後委員已清空；「請署長說明」屬議事句
        self.assertEqual(tracker.update("請署長說明"), "主席")

    def test_main_resolution_not_labeled_chair(self):
        roster = NameRoster(["洪孟楷"], ["洪孟楷"])
        tracker = SpeakerTracker(roster)
        self.assertEqual(tracker.update("請洪孟楷委員"), "主席")
        # 「改主決議」含「決議」二字，不得把委員發言誤判成主席議事段
        self.assertEqual(
            tracker.update("好 感謝召委 那本席這邊有60案跟62案 我已經簽署了改主決議那62案"),
            "洪孟楷")
        # 主席宣讀決議仍是主席
        self.assertEqual(
            tracker.update("第六十案我們改為主決議第七十四案保留送協商"), "主席")

    def test_thanks_records_name_for_retro_relabel(self):
        roster = NameRoster(["萬美玲"], ["萬美玲"])
        tracker = SpeakerTracker(roster)
        self.assertEqual(tracker.update("感謝萬美齡委員"), "主席")
        self.assertEqual(tracker.just_thanked, "萬美玲")

    def test_stopwords_not_names(self):
        tracker = SpeakerTracker()
        # 停用詞（各位/全體）不會被當成委員姓名；議事句一律歸「主席」
        for text in ("請問各位委員對議事錄有沒有意見",
                     "請各位委員參閱書面報告",
                     "現在我們請登記第一位委員"):
            self.assertEqual(tracker.update(text), "主席")


class TurnTimelineTests(unittest.TestCase):
    """P0-3：回合時間軸（召集委員正規化、致謝+邀請同句、不在、請官員）。"""

    def test_invite_with_jiaojicall(self):
        roster = NameRoster(["邱若華", "林俊憲"], ["邱若華", "林俊憲"])
        st = SpeakerTracker(roster)
        self.assertEqual(st.update("我們接下來請邱若華召集委員發言。"), "主席")
        self.assertEqual((st.turn_member, st.turn_event), ("邱若華", "start"))
        # 委員後續發言歸屬該委員（含官員回應也延用）
        self.assertEqual(st.update("署長我想要向您就教電商退訂"), "邱若華")
        self.assertEqual(st.update("跟委員報告，我們會處理"), "邱若華")

    def test_thanks_and_invite_same_sentence(self):
        roster = NameRoster(["陳清龍", "林俊憲"], ["陳清龍", "林俊憲"])
        st = SpeakerTracker(roster)
        st.update("請陳清龍委員發言")
        st.update("其實我覺得這個非常重要")
        self.assertEqual(
            st.update("謝謝陳清龍委員的發言。接著有請林俊憲召集委員質詢。"),
            "主席")
        self.assertEqual((st.turn_member, st.turn_event), ("林俊憲", "start"))

    def test_absent_member_clears_turn(self):
        roster = NameRoster(["洪孟楷"], ["洪孟楷"])
        st = SpeakerTracker(roster)
        st.update("請洪孟楷委員發言")
        self.assertEqual(st.update("好 接下來是何欣存委員不在"), "主席")
        self.assertEqual((st.turn_member, st.turn_event), ("", "end"))

    def test_official_invite_is_chair_not_previous_member(self):
        roster = NameRoster(["萬美玲"], ["萬美玲"])
        st = SpeakerTracker(roster)
        st.update("請萬美玲委員發言")
        st.update("這個部分我想請部長說明")
        self.assertEqual(st.update("好 謝謝召委我們先有請林部長"), "主席")

    def test_end_event_on_thanks(self):
        roster = NameRoster(["萬美玲"], ["萬美玲"])
        st = SpeakerTracker(roster)
        st.update("請萬美玲委員發言")
        self.assertEqual(st.update("感謝萬美齡委員"), "主席")
        self.assertEqual((st.turn_member, st.turn_event), ("", "end"))
        self.assertEqual(st.just_thanked, "萬美玲")


class ChairSynonymTests(unittest.TestCase):
    """使用者 2026-12-16：召委＝召集委員（校正表統一詞形＋tracker 視為委員）。"""

    def test_corrections_unify_zhaowei(self):
        from monitor.keywords import apply_corrections, load_keywords
        kw = load_keywords(Path(__file__).parent.parent / "keywords.yaml")
        for wrong in ("趙偉", "兆委", "召委", "招委"):
            self.assertEqual(apply_corrections(wrong, kw.corrections),
                             "召集委員", wrong)
        self.assertEqual(apply_corrections("召集委員", kw.corrections),
                         "召集委員")

    def test_tracker_handles_invite_with_zhaowei(self):
        roster = NameRoster(["邱若華"], ["邱若華"])
        st = SpeakerTracker(roster)
        self.assertEqual(st.update("我們接下來請邱若華召委發言"), "主席")
        self.assertEqual((st.turn_member, st.turn_event), ("邱若華", "start"))


class GazetteCorrectionTests(unittest.TestCase):
    """2026-12-15 公報比對（transcript-20261118-perfect.md）新增的校正/詞條。"""

    def _kw(self):
        from monitor.keywords import load_keywords
        return load_keywords(Path(__file__).parent.parent / "keywords.yaml")

    def test_names_from_gazette(self):
        from monitor.keywords import apply_corrections
        kw = self._kw()
        for wrong, right in [("陳青龍", "陳清龍"), ("黃建豪", "黃健豪"),
                             ("陳靜德", "陳金德"), ("賴之寶", "賴士葆"),
                             ("何欣存", "何欣純"), ("洪孟凱", "洪孟楷"),
                             ("許務葛", "徐富癸")]:
            self.assertIn(right, apply_corrections(wrong, kw.corrections),
                          wrong)

    def test_terms_from_gazette(self):
        from monitor.keywords import apply_corrections, match_text
        kw = self._kw()
        self.assertIn("數發部", apply_corrections("書法部", kw.corrections))
        self.assertIn("資通安全署", apply_corrections("治安署", kw.corrections))
        self.assertIn("深耕", apply_corrections("生根計畫", kw.corrections))
        for text, term in [("推動算力池與綠色低碳算力", "算力池"),
                           ("酷澎電商退訂困難", "酷澎"),
                           ("防制阻詐堵詐", "阻詐"),
                           ("數位人才深耕計畫", "數位人才深耕")]:
            m = match_text(text, kw)
            self.assertIn(term, m.all_hits, text)

    def test_officials_roster_from_gazette(self):
        from monitor.extract import NameRoster
        roster = NameRoster.load(
            Path(__file__).parent.parent / "legislators.yaml",
            committee="交通委員會")
        for name in ("林宜敬", "林俊秀", "蔡福隆", "王誠明", "施偉仁",
                     "龔化中", "陳金德", "陳為祥", "沈恆光"):
            self.assertIn(name, roster.officials, name)


class EconomicCommitteeTest(unittest.TestCase):
    """經濟委員會 12/16-17 中小企業發展條例審查：強/一般關鍵字＋委員會名單。"""

    def test_keywords(self):
        from monitor.keywords import load_keywords, match_text
        kw = load_keywords(Path(__file__).parent.parent / "keywords.yaml")
        for t, need in [("租稅優惠應擴大適用", "租稅優惠"),
                        ("研發投資抵減比率提高", "投資抵減"),
                        ("中小微企業轉型升級", "轉型升級"),
                        ("數位發展部應說明", "數位發展部")]:
            m = match_text(t, kw)
            self.assertEqual(m.level, "yellow", t)
            self.assertIn(need, m.all_hits, t)
        for t in ("研發", "補助", "輔導"):
            self.assertEqual(match_text(t, kw).level, "green", t)

    def test_committee_roster_file(self):
        import yaml
        d = yaml.safe_load((Path(__file__).parent.parent /
                            "economic-committee-roster.yaml").read_text(
                                encoding="utf-8"))
        self.assertEqual(len(d["members"]), 14)
        self.assertIn("鄭正鈐", d["members"])
        self.assertIn("鍾佳濱", d["members"])


class MeetingAdminTests(unittest.TestCase):
    def test_deadline_announcement_is_yellow(self):
        from monitor.keywords import load_keywords, match_text
        from pathlib import Path
        kw = load_keywords(Path(__file__).parent.parent / "keywords.yaml")
        m = match_text("委員提案請於12月21日下午5點前截止收件", kw)
        self.assertEqual(m.level, "yellow")
        self.assertIn("截止收件", m.all_hits)
        self.assertIn("政策規劃組（管考）", m.divisions)


class TextFileFieldTests(unittest.TestCase):
    def test_fields_written_to_alert_and_console(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "t.txt"
            txt.write_text(
                "0 現在我們請登記第一位委員\n"
                "10 萬美林委員發言\n"
                "60 數產署這筆預算凍結，請兩週內提出書面報告\n",
                encoding="utf-8")
            store = Store(Path(tmp) / "t.db")
            sid = store.start_session("t")
            roster = NameRoster(["萬美玲"], ["萬美玲"])
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with redirect_stdout(buf):
                run_text_file(str(txt), keywords=KW, store=store,
                              session_id=sid, roster=roster,
                              structured=False)
            row = store.conn.execute(
                "SELECT member, request, deadline FROM alerts").fetchone()
            store.close()
            self.assertEqual(row[0], "萬美玲")
            self.assertIn("提出書面報告", row[1] or "")
            self.assertEqual(row[2], "兩週內")
            self.assertIn("委員：萬美玲", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
