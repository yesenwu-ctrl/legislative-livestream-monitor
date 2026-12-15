"""三階段通報規格（2026-12-15）測試：Google Chat、第 1 階段不分級、
LINE 90% 降個人、第 2 階段摘要文件、第 3 階段管考與提醒（全部 mock）。"""
import io
import json
import sys
import tempfile
import threading
import unittest
import unittest.mock
import os
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.gchat import GChatClient, GChatNotifier, build_stage1_text, send_correction
from monitor.line import LineConfig, LineNotifier, build_card
from monitor.notify import Alert
from monitor.storage import Store


class _MockWebhook:
    def __init__(self):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length", 0))
                outer.requests.append(json.loads(self.rfile.read(n)))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _alert(level="yellow", **kw):
    base = dict(level=level, start_sec=5318.0,
                text="電商退訂困難，請數產署兩週內提出書面報告",
                keywords=["電子商務"], divisions=["平台經濟組"],
                youtube_link="https://www.youtube.com/watch?v=x&t=5318s",
                member="許智傑", request="兩週內提出書面報告", deadline="兩週內",
                summary="【事件】電商退訂爭議")
    base.update(kw)
    return Alert(**base)


class GChatTests(unittest.TestCase):
    def setUp(self):
        self.mock = _MockWebhook()
        self.client = GChatClient(self.mock.url)

    def tearDown(self):
        self.mock.close()

    def test_send_text_and_thread(self):
        ok = self.client.send("測試訊息", thread_key="許智傑:電子商務")
        self.assertTrue(ok)
        req = self.mock.requests[0]
        self.assertEqual(req["text"], "測試訊息")
        self.assertEqual(req["thread"]["threadKey"], "許智傑:電子商務")
        # 真 webhook 實測：messageReplyOption 會 400，不可帶
        self.assertNotIn("messageReplyOption", req)

    def test_dry_run_no_http(self):
        client = GChatClient(self.mock.url, dry_run=True)
        with redirect_stderr(io.StringIO()) as err:
            self.assertTrue(client.send("hi"))
        self.assertEqual(self.mock.requests, [])
        self.assertIn("dry-run", err.getvalue())

    def test_no_webhook_is_safe_noop(self):
        client = GChatClient("")
        with redirect_stderr(io.StringIO()):
            self.assertFalse(client.send("hi"))
        self.assertEqual(client.sent, 0)

    def test_stage1_text_has_public_and_internal_fields(self):
        text = build_stage1_text(_alert(), "交通委員會 115/11/18",
                                 include_internal=True)
        for field in ("交通委員會 115/11/18", "時間：01:28:38", "委員：許智傑",
                      "議題：電子商務", "委員要求：兩週內提出書面報告",
                      "期限：兩週內", "應分派（初步判斷）：平台經濟組",
                      "摘要：", "t=5318s"):
            self.assertIn(field, text)
        public_only = build_stage1_text(_alert(), "會議", include_internal=False)
        self.assertNotIn("應分派", public_only)
        self.assertNotIn("摘要", public_only)

    def test_correction_message(self):
        send_correction(self.client, "thread-1", "委員：許智傑",
                        "委員：林俊憲", "名冊校正")
        req = self.mock.requests[0]
        self.assertIn("更正", req["text"])
        self.assertIn("原通報「委員：許智傑」", req["text"])
        self.assertIn("應為「委員：林俊憲」", req["text"])
        self.assertEqual(req["thread"]["threadKey"], "thread-1")

    def test_notifier_thread_key_uses_member_and_topic(self):
        notifier = GChatNotifier(self.client, meeting="會議")
        notifier.notify(_alert(), alert_id=1)
        self.assertEqual(self.mock.requests[0]["thread"]["threadKey"],
                         "許智傑:電子商務")


class Stage1LineTests(unittest.TestCase):
    def test_stage1_card_is_neutral_and_public_only(self):
        card = build_card(_alert("yellow"), meeting="會議", stage1=True)
        header = card["contents"]["header"]
        self.assertEqual(header["backgroundColor"], "#1a73e8")
        self.assertIn("立法院提醒", header["contents"][0]["text"])
        blob = json.dumps(card, ensure_ascii=False)
        self.assertNotIn("應分派", blob)
        self.assertNotIn("摘要", blob)
        self.assertNotIn("分級", blob)
        self.assertIn("許智傑", blob)
        self.assertIn("t=5318s", blob)

    def test_stage1_yellow_pushes_immediately(self):
        config = LineConfig(group_id="G", user_id="U", token="t",
                            endpoint="http://127.0.0.1:1/x", stage1=True)
        notifier = LineNotifier(config)
        pushed = []
        notifier.client.push = lambda to, msgs: pushed.append((to, msgs)) or True
        notifier.notify(_alert("yellow"))
        self.assertEqual(len(pushed), 1)      # 不分級、不 buffer
        self.assertEqual(pushed[0][1][0]["type"], "flex")


class GChatStructuredTests(unittest.TestCase):
    def test_build_stage1_text_renders_structured(self):
        from monitor.gchat import build_stage1_text
        a = Alert(level="yellow", start_sec=10, text="t", keywords=["AI"],
                  divisions=[],
                  structured={"points": ["質詢重點一"],
                              "responders": [{"role": "主要",
                                              "name": "林宜敬",
                                              "title": "部長", "note": "",
                                              "points": ["回應一"]}],
                              "fallback": False})
        txt = build_stage1_text(a, "會議")
        self.assertIn("【質詢重點】", txt)
        self.assertIn("質詢重點一", txt)
        self.assertIn("回應一", txt)


class WebhookUrlCleanTests(unittest.TestCase):
    def test_angle_brackets_stripped(self):
        from monitor.gchat import _clean_url, load_webhook_url
        url = "https://chat.googleapis.com/v1/spaces/X/messages?key=k&token=t"
        self.assertEqual(_clean_url(f"<{url}>"), url)
        self.assertEqual(_clean_url(f"  <{url}>\n"), url)
        with unittest.mock.patch.dict("os.environ",
                                      {"GCHAT_WEBHOOK_URL": f"<{url}>"}):
            self.assertEqual(load_webhook_url(), url)

    def test_load_from_keychain_strips_brackets(self):
        from monitor import gchat
        url = "https://chat.googleapis.com/v1/spaces/X/messages?key=k&token=t"
        proc = unittest.mock.Mock(returncode=0, stdout=f"<{url}>\n")
        with unittest.mock.patch.dict("os.environ", {}, clear=False), \
                unittest.mock.patch.object(gchat.subprocess, "run",
                                           return_value=proc):
            os.environ.pop("GCHAT_WEBHOOK_URL", None)
            self.assertEqual(gchat.load_webhook_url(), url)


class Line90PercentTests(unittest.TestCase):
    def test_over_90_degrades_to_personal(self):
        store = Store(Path(tempfile.mkdtemp()) / "q.db")
        config = LineConfig(group_id="G1", user_id="U1", token="t",
                            endpoint="http://127.0.0.1:1/x")
        notifier = LineNotifier(config, store=store)
        notifier._quota = {"limit": 200, "used": 180, "remaining": 20}
        notifier.client.push = lambda to, msgs: (
            notifier._sent.append(to) if hasattr(notifier, "_sent") else
            pushed.append(to)) or True
        pushed = []
        with redirect_stderr(io.StringIO()):
            notifier.notify(_alert("red"))
        self.assertEqual(pushed[-1], "U1")     # 90% → 改推個人
        store.close()
