import io
import json
import os
import unittest
from unittest.mock import patch

from monitor import alert_format

SAMPLE = {
    "points": ["91APP 10/16 公告：1,329 個品牌、約 480 萬消費者受影響",
               "要求說明行政調查進度與懲處"],
    "responders": [
        {"role": "主要", "name": "林宜敬", "title": "部長", "note": "",
         "points": ["10/19 已邀資安院與外部專家進行行政調查"]},
        {"role": "輔助", "name": "黃雅萍", "title": "副署長",
         "note": "02:01:06 部長請副署長說明後接手",
         "points": ["91APP 已自行找第三方資安公司檢測"]},
    ],
    "fallback": False,
}


class AlertFormatTests(unittest.TestCase):
    def test_render_text(self):
        out = alert_format.render_text(SAMPLE)
        self.assertIn("主要：林宜敬 部長", out)
        self.assertIn("輔助：黃雅萍 副署長", out)
        self.assertNotIn("規則式", out)

    def test_render_flex(self):
        body = alert_format.render_flex_body(SAMPLE)
        texts = [c["text"] for c in body]
        self.assertTrue(any(t.startswith("　- ") for t in texts))

    def test_fallback_when_llm_down(self):
        with patch.object(alert_format, "gemini_structure", return_value=None), \
                patch.object(alert_format, "llm_structure", return_value=None):
            out = alert_format.structure(
                "91APP在10月16號公告資料庫遭攻擊1329個品牌480萬消費者受影響",
                ["91APP"])
        self.assertTrue(out["fallback"])
        self.assertIn("480萬", out["points"][0])


    def test_chinese_numerals_normalized_and_wrong_summary_dropped(self):
        raw = {
            "summary": "91APP 事件影響約四十八萬消費者。資安署已啟動調查。",
            "points": ["91APP 於十月十六日公告，影響一千三百二十九個品牌、"
                       "約四百八十萬消費者，每日約二百八十萬次攻擊"],
            "responders": []}
        src = ("91APP 在10月16號公告，1329個品牌約480萬消費者受影響，"
               "每日約280萬次攻擊")
        with patch.object(alert_format, "gemini_structure", return_value=None), \
                patch.object(alert_format, "llm_structure", return_value=raw):
            out = alert_format.structure(src, ["91APP"])
        alert_format.guard_role_reversal(out, src, officials=["林宜敬"],
                                         questioner="萬美玲")
        self.assertIn("1329", out["points"][0])
        self.assertIn("480萬", out["points"][0])
        self.assertIn("280萬", out["points"][0])
        self.assertIn("10月16", out["points"][0])
        self.assertIn("91APP", out["points"][0])
        self.assertNotIn("48萬", out.get("summary") or "")

    def test_structure_tw_and_drop_empty_responders(self):
        raw = {"points": ["合并简列 950 万科目自行调整并冻结 10%"],
               "responders": [
                   {"role": "主要或輔助", "name": "", "title": "", "points": []},
                   {"role": "主要", "name": "林宜敬", "title": "部长",
                    "points": ["已說明"]}]}
        with patch.object(alert_format, "gemini_structure", return_value=None), \
                patch.object(alert_format, "llm_structure", return_value=raw):
            out = alert_format.structure("x")
        self.assertIn("合併", out["points"][0])
        self.assertNotIn("简", out["points"][0])
        self.assertEqual(len(out["responders"]), 1)
        self.assertEqual(out["responders"][0]["title"], "部長")


    def test_filter_responders_keeps_only_officials(self):
        s = {"points": ["p"], "responders": [
            {"role": "主要", "name": "趙偉", "title": "立法院院長", "points": ["x"]},
            {"role": "主要", "name": "邱駿吉", "title": "委員", "points": ["y"]},
            {"role": "主要", "name": "林宜敬", "title": "部長", "points": ["z"]},
        ]}
        out = alert_format.filter_responders(s, ["林宜敬", "蔡福隆"])
        self.assertEqual([r["name"] for r in out["responders"]], ["林宜敬"])


    def test_gemini_first_when_key_present(self):
        body = {"candidates": [{"content": {"parts": [
            {"text": json.dumps({"points": ["重點1"], "responders": []})}]}}]}
        captured = {}

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["key"] = req.headers.get("X-goog-api-key")
            captured["body"] = json.loads(req.data.decode()) if req.data else {}
            return FakeResp(json.dumps(body).encode())

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch.object(alert_format.urllib.request, "urlopen",
                             side_effect=fake_urlopen), \
                patch.object(alert_format, "llm_structure",
                             side_effect=AssertionError("ollama called")):
            out = alert_format.structure("逐字稿原文")
        self.assertEqual(out["source"], "gemini")
        self.assertEqual(out["points"], ["重點1"])
        self.assertIn("gemini-flash-latest", captured["url"])
        self.assertEqual(captured["key"], "test-key")
        self.assertEqual(
            captured["body"]["generationConfig"]["thinkingConfig"]["thinkingBudget"], 0)

    def test_gemini_failure_falls_back_to_ollama(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch.object(alert_format.urllib.request, "urlopen",
                             side_effect=OSError("down")), \
                patch.object(alert_format, "llm_structure",
                             return_value={"points": ["本地重點"],
                                           "responders": []}):
            out = alert_format.structure("逐字稿原文")
        self.assertEqual(out["source"], "ollama")
        self.assertFalse(out["fallback"])

    def test_no_gemini_key_skips_cloud(self):
        env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(alert_format, "load_gemini_api_key",
                             return_value=""), \
                patch.object(alert_format.urllib.request, "urlopen",
                             side_effect=AssertionError("network called")), \
                patch.object(alert_format, "llm_structure", return_value=None):
            out = alert_format.structure("91APP公告480萬消費者受影響", ["91APP"])
        self.assertTrue(out["fallback"])
        self.assertEqual(out["source"], "rule")

    def test_gemini_key_env_priority_and_clean(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "  <test-key>  "}):
            self.assertEqual(alert_format.load_gemini_api_key(), "test-key")

    def test_gemini_key_falls_back_to_keychain(self):
        class FakeOut:
            returncode = 0
            stdout = "kc-key-123\n"
        env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(alert_format.subprocess, "run",
                             return_value=FakeOut()):
            self.assertEqual(alert_format.load_gemini_api_key(), "kc-key-123")

    def test_gemini_429_logs_reason_and_falls_back(self):
        import urllib.error
        from contextlib import redirect_stderr
        from email.message import Message
        body = json.dumps({"error": {
            "code": 429, "status": "RESOURCE_EXHAUSTED",
            "message": "Quota exceeded\nsecond line",
            "details": [{"violations": [{
                "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                "quotaValue": "20", "description": "per day limit"}]}]}}).encode()
        err = urllib.error.HTTPError(
            "https://example.test", 429, "Too Many Requests",
            Message(), io.BytesIO(body))
        buf = io.StringIO()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch.object(alert_format.urllib.request, "urlopen",
                             side_effect=err) as mocked, \
                patch.object(alert_format, "llm_structure",
                             return_value={"points": ["本地重點"],
                                           "responders": []}), \
                redirect_stderr(buf):
            out = alert_format.structure("逐字稿原文")
        self.assertEqual(out["source"], "ollama")
        log = buf.getvalue()
        self.assertIn("[LLM] 摘錄來源：ollama", log)
        self.assertIn("HTTP 429", log)
        self.assertIn("RESOURCE_EXHAUSTED", log)
        self.assertIn("Quota exceeded", log)
        self.assertNotIn("\nsecond line", log)
        self.assertEqual(mocked.call_count, 1)

    def test_structure_logs_gemini_source(self):
        from contextlib import redirect_stderr
        buf = io.StringIO()
        with patch.object(alert_format, "gemini_structure",
                          return_value={"points": ["重點1"], "responders": []}), \
                patch.object(alert_format, "llm_structure",
                             side_effect=AssertionError("ollama called")), \
                redirect_stderr(buf):
            out = alert_format.structure("逐字稿原文")
        self.assertEqual(out["source"], "gemini")
        self.assertIn("[LLM] 摘錄來源：gemini", buf.getvalue())

    def test_missing_key_warns_once(self):
        import io
        from contextlib import redirect_stderr
        alert_format._warned_no_key = False
        with patch.object(alert_format, "load_gemini_api_key", return_value=""):
            buf = io.StringIO()
            with redirect_stderr(buf):
                self.assertIsNone(alert_format.gemini_structure("x"))
                self.assertIsNone(alert_format.gemini_structure("y"))
        self.assertIn("GEMINI_API_KEY 未設定", buf.getvalue())
        self.assertEqual(buf.getvalue().count("GEMINI_API_KEY 未設定"), 1)

if __name__ == "__main__":
    unittest.main()
