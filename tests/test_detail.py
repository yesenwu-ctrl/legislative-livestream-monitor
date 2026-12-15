"""詳版摘要（六塊格式）測試：切題、數字表、事實護欄（不呼叫 LLM）。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.detail_doc import build_topic_section, split_topics
from monitor.storage import Store
from monitor.detail_doc import generate_detail


class SplitTopicsTests(unittest.TestCase):
    def test_cue_and_keyword_split(self):
        rows = [
            (10.0, "我想請教 91APP 資料庫被駭，1,329 個品牌", "萬美玲"),
            (20.0, "480 萬消費者受影響", "萬美玲"),
            (30.0, "另外半導體業者 SEMI-E187 標準呢", "萬美玲"),
            (40.0, "年底前發第一張 certificate", "萬美玲"),
        ]
        topics = split_topics(rows, ["91APP", "SEMI-E187"])
        self.assertEqual(len(topics), 2)
        self.assertIn("1,329", "".join(t for _, t, _ in topics[0]["rows"]))

    def test_number_extraction_and_guard(self):
        topic = {"start": 10.0, "end": 20.0,
                 "rows": [(10.0, "91APP 有 1,329 個品牌、約 480 萬消費者", "萬美玲")],
                 "kw": {"91APP"}}
        text = build_topic_section(1, topic, "會議", "林宜敬 部長", use_llm=False)
        for label in ("**一句話**", "**背景與事由**", "**委員質詢重點**",
                      "**受質詢人回應**", "**數字／期限**", "**委員要求／待追蹤**"):
            self.assertIn(label, text)
        self.assertIn("480", text)


class GenerateDetailTests(unittest.TestCase):
    def test_generate_writes_md(self):
        store = Store(Path(tempfile.mkdtemp()) / "d.db")
        sid = store.start_session("v", model="m")
        for i, t in enumerate(["我想請教 91APP 有 1,329 個品牌 480 萬消費者",
                               "另外半導體 SEMI-E187 年底前取證"]):
            store.add_segment(sid, 10.0 + i * 10, 20.0 + i * 10, t, "yellow",
                              member="萬美玲")
        out = Path(tempfile.mkdtemp())
        res = generate_detail(store, sid, "萬美玲", "會議", out, use_llm=False)
        self.assertGreaterEqual(res["topics"], 1)
        fake_md = Path(res["path"]).read_text(encoding="utf-8")
        self.assertIn("萬美玲 質詢詳版摘要", fake_md)
        store.close()


if __name__ == "__main__":
    unittest.main()
