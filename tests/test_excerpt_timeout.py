"""017：摘錄順序、逾時重試、串行排隊與主要回應規則補答。"""
import io
import json
import os
import threading
import time
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from monitor import alert_format
from monitor.extract import NameRoster
from monitor.resources import local_inference_lock


class _FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ExcerptTimeoutTests(unittest.TestCase):
    def test_excerpt_order_and_rule_marker(self):
        with patch.object(alert_format, "gemini_structure", return_value=None), \
                patch.object(alert_format, "llm_structure", return_value=None):
            out = alert_format.structure(
                "91APP 在10月16號公告，1329個品牌480萬消費者受影響",
                ["91APP"])
        self.assertEqual(out["source"], "rule")
        self.assertTrue(out["fallback"])
        self.assertIn("（規則式摘錄）", alert_format.render_text(out))

    def test_cloud_payload_only_public_text(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode())
            body = {"candidates": [{"content": {"parts": [
                {"text": json.dumps({"points": ["公開重點"],
                                     "responders": []})}]}}]}
            return _FakeResp(json.dumps(body).encode())

        src = ("【待核對】內部註記不應上雲\n"
               "[00:10] 公開質詢文字 91APP 480萬消費者\n"
               "【內部判斷】不要送出")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch.object(alert_format.urllib.request, "urlopen",
                             side_effect=fake_urlopen):
            out = alert_format.structure(src, ["91APP"])
        sent = (captured["body"]["contents"][0]["parts"][0]["text"])
        self.assertEqual(out["source"], "gemini")
        self.assertIn("公開質詢文字", sent)
        self.assertNotIn("內部註記", sent)
        self.assertNotIn("【待核對】", sent)
        self.assertNotIn("【內部判斷】", sent)

    def test_local_timeout_retry_once_and_timeout_lengthened(self):
        timeouts = []

        def fake_urlopen(req, timeout=None):
            timeouts.append(timeout)
            raise TimeoutError("timed out")

        buf = io.StringIO()
        with patch.object(alert_format.urllib.request, "urlopen",
                          side_effect=fake_urlopen), redirect_stderr(buf):
            out = alert_format.llm_structure("逐字稿")
        self.assertIsNone(out)
        # 初次 + 重試一次 = 2 次；單次 timeout 依實測拉長至 180 秒
        self.assertEqual(len(timeouts), 2)
        self.assertGreaterEqual(min(timeouts), 150)
        self.assertTrue(all(t == alert_format.LOCAL_EXCERPT_TIMEOUT
                            for t in timeouts))
        log = buf.getvalue()
        self.assertIn("Ollama 逾時", log)
        self.assertIn("重試一次", log)

    def test_local_llm_calls_are_serialized(self):
        active = {"now": 0, "max": 0}
        lock = threading.Lock()

        class SlowResp(_FakeResp):
            def read(self, *a, **k):
                with lock:
                    active["now"] += 1
                    active["max"] = max(active["max"], active["now"])
                time.sleep(0.08)
                with lock:
                    active["now"] -= 1
                payload = {"response": json.dumps({
                    "points": ["本地重點"], "responders": []})}
                return json.dumps(payload).encode()

        def fake_urlopen(req, timeout=None):
            return SlowResp()

        results = []

        def worker():
            results.append(alert_format.llm_structure("逐字稿"))

        with patch.object(alert_format.urllib.request, "urlopen",
                          side_effect=fake_urlopen):
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
        self.assertEqual(len(results), 2)
        self.assertEqual(active["max"], 1, "本機摘錄須串行，不可重疊執行")

    def test_resource_lock_blocks_second_worker(self):
        order = []
        started = threading.Event()
        release = threading.Event()

        def first():
            with local_inference_lock("test1"):
                order.append("first-in")
                started.set()
                release.wait(2)
                order.append("first-out")

        def second():
            started.wait(2)
            with local_inference_lock("test2"):
                order.append("second-in")

        t1 = threading.Thread(target=first)
        t2 = threading.Thread(target=second)
        t1.start()
        t2.start()
        time.sleep(0.05)
        self.assertEqual(order, ["first-in"])
        release.set()
        t1.join(5)
        t2.join(5)
        self.assertEqual(order, ["first-in", "first-out", "second-in"])

    def test_rule_supplements_empty_main_response_and_marks_source(self):
        r = NameRoster(["林俊憲"], ["林俊憲"])
        r.chair = "林俊憲"
        r.officials = ["林宜敬"]
        r.official_roles = [("數位發展部", "部長", "林宜敬")]
        src = ("[00:10] 本席請教部長 TW-SERCC 會員數為什麼只有 2350。"
               "[00:20] 謝謝委員的提醒的確TWS3CC是這一波我們面對這個AI駭客"
               "攻擊最有效的工具之一因為這種新的漏洞現在都可以用AI的工具去發現。")
        out = {
            "summary": "委員詢問會員數。",
            "points": ["委員質疑會員數僅 2350 人。", "委員要求說明進度。",
                       "委員關注資安攻擊。"],
            "responders": [{"role": "主要", "name": "林宜敬",
                            "title": "部長", "note": "", "points": []}],
            "fallback": False, "source": "ollama",
        }
        res = alert_format.guard_role_reversal(
            out, src, officials=r.officials, roster=r,
            questioner="林俊憲", chair="林俊憲",
            primary_official="林宜敬 部長", focus_keywords=["資安"])
        main = res["responders"][0]
        self.assertTrue(main["points"])
        self.assertNotEqual(main["points"], ["主要受質詢人未回應"])
        self.assertEqual(main.get("source"), "rule")
        txt = alert_format.render_text(res)
        self.assertIn("主要：林宜敬 部長", txt)
        self.assertIn("（規則式摘錄）", txt)

    def test_timeout_values_live_in_config_with_rationale(self):
        from pathlib import Path
        from monitor.excerpt_config import CONFIG, CONFIG_PATH, load_excerpt_config
        raw = Path(CONFIG_PATH).read_text(encoding="utf-8")
        self.assertIn("依據", raw)
        self.assertIn("83.9", raw)
        self.assertIn("local_timeout_sec: 180", raw)
        self.assertEqual(CONFIG["local_timeout_sec"], 180.0)
        self.assertEqual(CONFIG["local_max_attempts"], 2)
        self.assertEqual(alert_format.LOCAL_EXCERPT_TIMEOUT,
                         CONFIG["local_timeout_sec"])
        self.assertEqual(alert_format.GEMINI_EXCERPT_TIMEOUT,
                         CONFIG["gemini_timeout_sec"])
        self.assertEqual(alert_format.STRUCTURED_BUDGET,
                         CONFIG["structured_budget_sec"])
        with patch.dict(os.environ, {"MONITOR_OLLAMA_TIMEOUT": "210"}):
            self.assertEqual(
                load_excerpt_config()["local_timeout_sec"], 210.0)

    def test_empty_main_response_without_official_reply_is_explicit(self):
        r = NameRoster(["林俊憲"], ["林俊憲"])
        r.chair = "林俊憲"
        r.officials = ["林宜敬"]
        r.official_roles = [("數位發展部", "部長", "林宜敬")]
        out = {
            "summary": "委員詢問預算凍結原因。",
            "points": ["委員詢問預算凍結原因。", "委員要求說明。",
                       "委員關注執行進度。"],
            "responders": [{"role": "主要", "name": "林宜敬",
                            "title": "部長", "note": "", "points": []}],
            "fallback": False, "source": "ollama",
        }
        res = alert_format.guard_role_reversal(
            out, "[00:10] 本席請教部長這筆預算為什麼凍結。",
            officials=r.officials, roster=r,
            questioner="林俊憲", chair="林俊憲",
            primary_official="林宜敬 部長", focus_keywords=["預算"])
        main = res["responders"][0]
        self.assertEqual(main["points"], ["主要受質詢人未回應"])


if __name__ == "__main__":
    unittest.main()
