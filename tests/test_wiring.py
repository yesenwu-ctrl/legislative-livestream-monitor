"""雙線接線回歸：即時線 Alert.structured、會後線 summarize_turn 走順稿檢查。"""
import os, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
from monitor.keywords import load_keywords
from monitor.pipeline import run_text_file
from monitor.storage import Store
from monitor.turn_summary import summarize_turn

KW = load_keywords(Path(__file__).parent.parent / "keywords.yaml")

class Capture:
    def __init__(self): self.alerts=[]
    def notify(self, alert, alert_id=None): self.alerts.append(alert)
    def notify_followup(self, follow): pass

class TestWiring(unittest.TestCase):
    def test_immediate_alert_carries_structured(self):
        cap = Capture()
        fake = {"points": ["91APP資料庫遭攻擊"], "responders": [], "fallback": False}
        with tempfile.TemporaryDirectory() as d:
            txt = Path(d)/"t.txt"
            txt.write_text("[0] 萬美玲委員質詢數位產業署，91APP資料庫遭攻擊，1329個品牌、480萬消費者受影響，請說明行政調查進度\n", encoding="utf-8")
            store = Store(str(Path(d)/"db.sqlite"))
            sid = store.start_session("test")
            with patch.dict(os.environ, {"MONITOR_STRUCTURED": "1"}), \
                 patch("monitor.alert_format.structure", return_value=fake):
                run_text_file(str(txt), keywords=KW, store=store, session_id=sid, notifier=cap)
        self.assertTrue(cap.alerts, "應產生即時通報")
        s = cap.alerts[0].structured
        self.assertIsInstance(s, dict)
        self.assertTrue(s.get("points"), "定版格式須有質詢重點")

    def test_default_asr_is_breeze(self):
        from monitor.pipeline import DEFAULT_MODEL, Transcriber
        import inspect
        self.assertIn("Breeze-ASR-25", DEFAULT_MODEL)
        sig = inspect.signature(Transcriber.__init__)
        self.assertEqual(sig.parameters["model"].default, DEFAULT_MODEL)

    def test_post_meeting_summary_uses_smoothing_path(self):
        # 無 Ollama 時順稿退規則清理、摘要退規則式，不得拋錯且須有輸出
        out = summarize_turn({"text": "委員質詢數位產業署，480萬消費者受影響，要求說明調查進度"}, ["數位產業署"])
        self.assertTrue(out.strip())

if __name__ == "__main__":
    unittest.main()
