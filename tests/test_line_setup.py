"""LINE-SETUP.md 對應測試：webhook 簽章、userId/groupId 取得、
額度查詢與降級、冪等、卡片欄位。全部用本機 mock，不需真實金鑰。"""
import base64
import hashlib
import hmac
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.line import LineClient, LineConfig, LineNotifier, build_card
from monitor.line_webhook import (extract_ids, load_secret, make_server, mask,
                                  verify_signature, write_env)
from monitor.notify import Alert
from monitor.storage import Store

SECRET = "test-channel-secret"


def sign(body: bytes, secret: str = SECRET, algo=hashlib.sha256) -> str:
    return base64.b64encode(
        hmac.new(secret.encode(), body, algo).digest()).decode()


class _MockApi:
    """Mock for push / quota / consumption / members-count."""

    def __init__(self, limit=200, used=10, members=5):
        self.requests = []
        self.limit = limit
        self.used = used
        self.members = members
        self.push_status = 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, payload, status=200):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                outer.requests.append(("GET", self.path))
                if self.path == "/v2/bot/message/quota":
                    if outer.limit is None:
                        self._json({"type": "none"})
                    else:
                        self._json({"type": "limited", "value": outer.limit})
                elif self.path == "/v2/bot/message/quota/consumption":
                    self._json({"totalUsage": outer.used})
                elif self.path.startswith("/v2/bot/group/") and \
                        self.path.endswith("/members/count"):
                    self._json({"count": outer.members})
                else:
                    self._json({"message": "not found"}, 404)

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length).decode())
                outer.requests.append(("POST", self.path, body))
                if outer.push_status != 200:
                    self._json({"message": "error"}, outer.push_status)
                    return
                self._json({})

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.push_url = self.base + "/v2/bot/message/push"
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def alert(level="red"):
    return Alert(level=level, start_sec=180.0,
                 text="數產署這筆預算凍結，請兩週內提出書面報告",
                 keywords=["數產署", "預算凍結"], divisions=["政策規劃組（管考）"],
                 youtube_link="https://www.youtube.com/watch?v=x&t=180s")


class WebhookTests(unittest.TestCase):
    def test_valid_signature_accepted(self):
        body = b'{"events":[]}'
        self.assertTrue(verify_signature(body, sign(body), SECRET))

    def test_sha512_signature_also_accepted(self):
        body = b'{"events":[]}'
        self.assertTrue(verify_signature(
            body, sign(body, algo=hashlib.sha512), SECRET))

    def test_wrong_signature_rejected(self):
        body = b'{"events":[]}'
        self.assertFalse(verify_signature(body, sign(body, "other"), SECRET))
        self.assertFalse(verify_signature(body, "", SECRET))

    def test_extract_only_ids(self):
        payload = {"events": [
            {"type": "message", "source": {"type": "user", "userId": "U123"},
             "message": {"text": "個資不該被記錄"}},
            {"type": "join", "source": {"type": "group", "groupId": "G456",
                                        "userId": "U123"}},
        ]}
        ids = extract_ids(payload)
        self.assertEqual(ids["userId"], "U123")
        self.assertEqual(ids["groupId"], "G456")
        self.assertEqual(ids["type"], "user")
        self.assertNotIn("個資", json.dumps(ids, ensure_ascii=False))

    def test_write_env_creates_and_updates(self):
        tmp = Path(tempfile.mkdtemp()) / ".env"
        tmp.write_text("LINE_CHANNEL_ACCESS_TOKEN=tok\n", encoding="utf-8")
        updated = write_env({"userId": "U1", "groupId": "G1"}, tmp)
        self.assertEqual(sorted(updated), ["LINE_GROUP_ID", "LINE_USER_ID"])
        content = tmp.read_text(encoding="utf-8")
        self.assertIn("LINE_CHANNEL_ACCESS_TOKEN=tok", content)
        self.assertIn("LINE_USER_ID=U1", content)
        write_env({"userId": "U2"}, tmp)
        self.assertIn("LINE_USER_ID=U2", tmp.read_text(encoding="utf-8"))
        self.assertEqual(tmp.stat().st_mode & 0o777, 0o600)

    def test_mask_hides_id(self):
        self.assertEqual(mask("U1234567890abcdef"), "…cdef")

    def test_secret_missing_raises_without_value(self):
        import os
        old = os.environ.pop("LINE_CHANNEL_SECRET", None)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                load_secret(Path(tempfile.mkdtemp()) / ".env",
                            keychain_service="pi-line-secret-does-not-exist")
            self.assertIn("LINE_CHANNEL_SECRET", str(ctx.exception))
        finally:
            if old:
                os.environ["LINE_CHANNEL_SECRET"] = old

    def test_server_roundtrip(self):
        tmp = Path(tempfile.mkdtemp()) / ".env"
        server = make_server(0, SECRET, tmp)
        port = server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            body = json.dumps({"events": [
                {"source": {"type": "user", "userId": "U9"}}]}).encode()
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/callback", data=body, method="POST",
                headers={"X-Line-Signature": sign(body),
                         "Content-Type": "application/json"})
            with redirect_stderr(io.StringIO()), \
                    urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 200)
            self.assertIn("LINE_USER_ID=U9", tmp.read_text(encoding="utf-8"))
            bad = urllib.request.Request(
                f"http://127.0.0.1:{port}/callback", data=body, method="POST",
                headers={"X-Line-Signature": "bad"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad)
            self.assertEqual(ctx.exception.code, 401)
            self.assertNotIn("LINE_GROUP_ID", tmp.read_text(encoding="utf-8"))
        finally:
            server.shutdown()
            server.server_close()


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.api = _MockApi(limit=200, used=10, members=5)
        self.store = Store(Path(tempfile.mkdtemp()) / "q.db")

    def tearDown(self):
        self.store.close()
        self.api.close()

    def _notifier(self, **kw):
        config = LineConfig(group_id="G1", user_id="U1", token="t",
                            endpoint=self.api.push_url, **kw)
        return LineNotifier(config, store=self.store)

    def test_quota_endpoint_reads_limit_and_usage(self):
        client = LineClient(LineConfig(token="t", endpoint=self.api.push_url))
        quota = client.quota()
        self.assertEqual(quota, {"limit": 200, "used": 10, "remaining": 190})

    def test_group_member_count_used_as_cost(self):
        client = LineClient(LineConfig(token="t", endpoint=self.api.push_url))
        self.assertEqual(client.group_member_count("G1"), 5)
        notifier = self._notifier()
        notifier.notify(alert("red"))
        self.assertEqual(self.store.line_quota_count(), 5)   # 群組 5 人扣 5 則

    def test_low_quota_degrades_red_to_personal(self):
        self.api.limit, self.api.used = 200, 197      # 剩 3 則 < 群組 5 人
        notifier = self._notifier()
        with redirect_stderr(io.StringIO()) as err:
            notifier.notify(alert("red"))
        # 98.5%（≥90%）走三階段規格的「改推個人」路徑
        self.assertTrue("降級" in err.getvalue() or "改推個人" in err.getvalue())
        pushes = [r for r in self.api.requests if r[0] == "POST"]
        alert_pushes = [r for r in pushes
                        if r[2]["messages"][0]["type"] == "flex"]
        self.assertEqual(alert_pushes[0][2]["to"], "U1")
        # 降級那則 1 則（80% 警戒提醒另計 1 則）
        self.assertGreaterEqual(self.store.line_quota_count(), 1)

    def test_exhausted_quota_skips_and_records_locally(self):
        self.api.limit, self.api.used = 200, 199     # 剩 1 則，但仍需 5
        config = LineConfig(group_id="G1", user_id="", token="t",
                            endpoint=self.api.push_url)
        notifier = LineNotifier(config, store=self.store)
        with redirect_stderr(io.StringIO()) as err:
            notifier.notify(alert("red"))
        self.assertIn("額度不足", err.getvalue())
        self.assertEqual(notifier.skipped_quota, 1)
        self.assertEqual([r for r in self.api.requests if r[0] == "POST"], [])
        statuses = [r[0] for r in self.store.conn.execute(
            "SELECT status FROM line_pushes")]
        self.assertEqual(statuses, ["skipped_quota"])

    def test_duplicate_alert_not_pushed_twice(self):
        notifier = self._notifier()
        notifier.notify(alert("red"), alert_id=42)
        notifier.notify(alert("red"), alert_id=42)      # 重跑同一 alert
        pushes = [r for r in self.api.requests if r[0] == "POST"]
        self.assertEqual(len(pushes), 1)
        self.assertEqual(notifier.duplicates, 1)

    def test_unlimited_quota_never_blocks(self):
        self.api.limit = None
        notifier = self._notifier()
        notifier.notify(alert("red"))
        self.assertEqual(notifier.degraded, 0)
        self.assertEqual(notifier.skipped_quota, 0)

    def test_quota_check_can_be_disabled(self):
        self.api.limit, self.api.used = 200, 200
        notifier = self._notifier(check_quota=False)
        notifier.notify(alert("red"))
        pushes = [r for r in self.api.requests if r[0] == "POST"]
        self.assertEqual(len(pushes), 1)


class DigestTests(unittest.TestCase):
    def test_digest_includes_member_and_meeting(self):
        from monitor.line import build_digest
        item = alert()
        item.level = "yellow"
        item.member = "萬美玲"
        msg = build_digest([item], meeting="立法院第11屆第6會期交通委員會第7次全體委員會議")
        self.assertIn("立法院第11屆第6會期交通委員會第7次全體委員會議", msg["text"])
        self.assertIn("萬美玲｜", msg["text"])

    def test_digest_without_member_has_no_separator(self):
        from monitor.line import build_digest
        item = alert()
        item.level = "yellow"
        msg = build_digest([item], meeting="會議")
        self.assertNotIn("｜", msg["text"].split("\n")[1])


class CardFieldTests(unittest.TestCase):
    def test_card_has_required_labels_and_unknown_markers(self):
        card = build_card(alert(), meeting="交通委員會")
        texts = [x.get("text", "") for x in
                 card["contents"]["body"]["contents"] if x["type"] == "text"]
        for label in ("分級", "時間", "質詢委員", "被質詢人", "議題", "要求",
                      "期限", "應分派"):
            self.assertTrue(any(t.startswith(label) for t in texts), label)
        # 未提供被質詢人時顯示（待核對）；要求／期限無內容顯示「無」
        self.assertEqual(sum("待核對" in t for t in texts), 1)

    def test_card_uses_member_request_deadline_when_present(self):
        item = alert()
        item.member, item.request, item.deadline = "萬美玲", "兩週內提出書面報告", "2026-12-01"
        card = build_card(item)
        blob = json.dumps(card, ensure_ascii=False)
        for value in ("萬美玲", "兩週內提出書面報告", "2026-12-01"):
            self.assertIn(value, blob)


if __name__ == "__main__":
    unittest.main()


class QuotaThresholdTests(unittest.TestCase):
    """P0-3：50%/80% 各推一次提醒；90% 黃色僅彙整（紅色照常）。"""

    def setUp(self):
        self.store = Store(Path(tempfile.mkdtemp()) / "q.db")

    def tearDown(self):
        self.store.close()

    def _notifier(self, limit, used, members=2):
        api = _MockApi(limit=limit, used=used, members=members)
        self.addCleanup(api.close)
        config = LineConfig(group_id="G1", user_id="U1", token="t",
                            endpoint=api.push_url, digest_minutes=60)
        return LineNotifier(config, store=self.store), api

    def test_50_percent_warning_once(self):
        notifier, api = self._notifier(200, 100)
        notifier.notify(alert("red"))
        texts = [r[2]["messages"][0].get("text", "")
                 for r in api.requests if r[0] == "POST"]
        self.assertTrue(any("50%" in t or "100/200" in t for t in texts))
        self.assertEqual(notifier.quota_warnings, [50])
        # 第二次不再重複提醒
        notifier.notify(alert("red"))
        self.assertEqual(notifier.quota_warnings, [50])

    def test_80_percent_warning(self):
        notifier, api = self._notifier(200, 160)
        notifier.notify(alert("red"))
        self.assertEqual(notifier.quota_warnings, [80])

    def test_90_percent_yellow_only_digest_red_normal(self):
        notifier, api = self._notifier(200, 180)
        notifier.notify(alert("yellow"))
        self.assertEqual([r for r in api.requests if r[0] == "POST"], [])
        notifier.flush()          # 90% 時黃色只以彙整送出
        self.assertTrue(any(r[2]["messages"][0]["type"] == "text"
                            for r in api.requests if r[0] == "POST"))
        before = len([r for r in api.requests if r[0] == "POST"])
        notifier.notify(alert("red"))
        self.assertEqual(
            len([r for r in api.requests if r[0] == "POST"]), before + 1)

    def test_no_warning_below_50(self):
        notifier, api = self._notifier(200, 10)
        notifier.notify(alert("red"))
        self.assertEqual(notifier.quota_warnings, [])
