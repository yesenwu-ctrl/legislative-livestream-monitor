"""LINE 推播測試（v5）。不需要真實 token：用本機 mock server。

跑法：python -m unittest discover -s tests -v
"""
import io
import json
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.cli import build_notifier, build_parser, validate_args
from monitor.line import (LineClient, LineConfig, LineConfigError,
                          LineNotifier, build_card, build_digest, load_token)
from monitor.notify import Alert, ConsoleNotifier, FanoutNotifier
from monitor.storage import Store


class _MockLine:
    """Tiny HTTP server capturing push requests."""

    def __init__(self, status=200, fail_first=0):
        self.requests = []
        self.status = status
        self.fail_first = fail_first
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode("utf-8")
                outer.requests.append({
                    "path": self.path,
                    "auth": self.headers.get("Authorization", ""),
                    "body": json.loads(body),
                })
                if outer.fail_first > 0:
                    outer.fail_first -= 1
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b'{"message":"boom"}')
                    return
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = (f"http://127.0.0.1:{self.server.server_port}"
                    "/v2/bot/message/push")
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def alert(level="red", start=180.0, link="https://www.youtube.com/watch?v=x&t=180s"):
    return Alert(level=level, start_sec=start,
                 text="數產署這筆預算凍結，請兩週內提出書面報告",
                 keywords=["數產署", "預算凍結", "書面報告"],
                 divisions=["政策規劃組（管考）"], youtube_link=link,
                 source="questioning")


class CardTests(unittest.TestCase):
    def test_red_card_has_level_colour_and_link(self):
        card = build_card(alert(), meeting="交通委員會 115/11/18")
        self.assertEqual(card["type"], "flex")
        bubble = card["contents"]
        self.assertEqual(bubble["header"]["backgroundColor"], "#D93025")
        self.assertIn("交通委員會", json.dumps(bubble, ensure_ascii=False))
        button = bubble["footer"]["contents"][0]["action"]
        self.assertEqual(button["type"], "uri")
        self.assertTrue(button["uri"].endswith("t=180s"))

    def test_card_without_link_has_no_footer(self):
        card = build_card(alert(link=None))
        self.assertNotIn("footer", card["contents"])

    def test_long_quote_is_truncated(self):
        long_alert = alert()
        long_alert.text = "預算" * 2000
        card = build_card(long_alert)
        body = card["contents"]["body"]["contents"]
        self.assertLessEqual(len(body[-1]["text"]), 901)

    def test_digest_lists_items(self):
        msg = build_digest([alert("yellow", 60.0), alert("yellow", 120.0)])
        self.assertEqual(msg["type"], "text")
        self.assertIn("2 則", msg["text"])
        self.assertIn("01:00", msg["text"])


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.mock = _MockLine()
        self.store = Store(Path(tempfile.mkdtemp()) / "line.db")

    def tearDown(self):
        self.store.close()
        self.mock.close()

    def _notifier(self, **kw):
        base = dict(group_id="GROUP1", user_id="USER1", token="test-token",
                    endpoint=self.mock.url, digest_minutes=60)
        base.update(kw)
        config = LineConfig(**base)
        return LineNotifier(config, store=self.store, meeting="測試會議")

    def test_red_pushes_to_group_immediately(self):
        notifier = self._notifier()
        notifier.notify(alert("red"), alert_id=None)
        self.assertEqual(len(self.mock.requests), 1)
        request = self.mock.requests[0]
        self.assertEqual(request["body"]["to"], "GROUP1")
        self.assertEqual(request["body"]["messages"][0]["type"], "flex")
        self.assertEqual(request["auth"], "Bearer test-token")
        self.assertEqual(self.store.line_quota_count(), 1)

    def test_yellow_waits_for_digest_then_pushes_to_group(self):
        notifier = self._notifier()
        notifier.notify(alert("yellow", 60.0))
        notifier.notify(alert("yellow", 120.0))
        self.assertEqual(self.mock.requests, [])          # 尚未推
        notifier.flush()
        self.assertEqual(len(self.mock.requests), 1)
        request = self.mock.requests[0]
        # 2026-12-15 起黃色彙整也推群組（未設 group 才退回個人）
        self.assertEqual(request["body"]["to"], "GROUP1")
        self.assertEqual(request["body"]["messages"][0]["type"], "text")
        self.assertIn("2 則", request["body"]["messages"][0]["text"])
        self.assertEqual(self.store.line_quota_count(), 1)

    def test_green_never_pushes(self):
        notifier = self._notifier()
        notifier.notify(alert("green"))
        notifier.flush()
        self.assertEqual(self.mock.requests, [])
        self.assertEqual(notifier.skipped, 1)

    def test_dry_run_does_not_call_api(self):
        notifier = self._notifier(dry_run=True, token="")
        with redirect_stderr(io.StringIO()) as err:
            notifier.notify(alert("red"))
        self.assertEqual(self.mock.requests, [])
        self.assertIn("dry-run", err.getvalue())
        # 乾跑不扣額度、不寫入 sent
        self.assertEqual(self.store.line_quota_count(), 0)
        statuses = [r[0] for r in self.store.conn.execute(
            "SELECT status FROM line_pushes")]
        self.assertEqual(statuses, ["dry_run"])

    def test_failure_does_not_count_quota_and_retries(self):
        self.mock.close()
        self.mock = _MockLine(status=400)
        notifier = self._notifier()
        with redirect_stderr(io.StringIO()):
            notifier.notify(alert("red"))
        self.assertEqual(self.store.line_quota_count(), 0)
        self.assertEqual(notifier.client.failed, 1)

    def test_retry_then_success(self):
        self.mock.close()
        self.mock = _MockLine(fail_first=1)
        notifier = self._notifier()
        notifier.notify(alert("red"))
        self.assertEqual(len(self.mock.requests), 2)   # 第一次 500、重試成功
        self.assertEqual(self.store.line_quota_count(), 1)

    def test_quota_warning_at_threshold(self):
        notifier = self._notifier(quota_warn=1)
        with redirect_stderr(io.StringIO()) as err:
            notifier.notify(alert("red"))
        self.assertIn("200", err.getvalue())

    def test_push_row_recorded(self):
        notifier = self._notifier()
        notifier.notify(alert("red"))
        rows = self.store.conn.execute(
            "SELECT level, target, status, messages FROM line_pushes"
        ).fetchall()
        self.assertEqual(rows, [("red", "GROUP1", "sent", 1)])


class ConfigTests(unittest.TestCase):
    def test_missing_token_raises_without_leaking(self):
        parser = build_parser()
        args = parser.parse_args(["--file", "x.m4a", "--line",
                                  "--line-group-id", "G1",
                                  "--line-token-command", "true"])
        store = Store(Path(tempfile.mkdtemp()) / "t.db")
        try:
            with self.assertRaises(LineConfigError) as ctx:
                build_notifier(args, store)
            self.assertIn("token", str(ctx.exception))
            self.assertNotIn("Bearer", str(ctx.exception))
        finally:
            store.close()

    def test_dry_run_needs_no_token(self):
        parser = build_parser()
        args = parser.parse_args(["--file", "x.m4a", "--line-dry-run",
                                  "--line-group-id", "G1"])
        store = Store(Path(tempfile.mkdtemp()) / "t.db")
        try:
            built = build_notifier(args, store)
            self.assertIsInstance(built, tuple)
        finally:
            store.close()

    def test_group_id_requires_line_flag(self):
        parser = build_parser()
        args = parser.parse_args(["--file", "x.m4a", "--line-group-id", "G1"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            validate_args(parser, args)

    def test_env_token_wins_over_env_file(self):
        import os
        old = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
        os.environ["LINE_CHANNEL_ACCESS_TOKEN"] = "from-env"
        try:
            self.assertEqual(load_token(), "from-env")
        finally:
            if old is None:
                os.environ.pop("LINE_CHANNEL_ACCESS_TOKEN", None)
            else:
                os.environ["LINE_CHANNEL_ACCESS_TOKEN"] = old


class FanoutTests(unittest.TestCase):
    def test_failing_notifier_does_not_block_others(self):
        calls = []

        class Boom:
            def notify(self, alert):
                raise RuntimeError("down")

        class Ok:
            def notify(self, alert):
                calls.append(alert.level)

        fanout = FanoutNotifier(Boom(), Ok())
        with redirect_stderr(io.StringIO()):
            fanout.notify(alert("red"))
        self.assertEqual(calls, ["red"])

    def test_console_notifier_accepts_alert_id_kwarg(self):
        with redirect_stderr(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            ConsoleNotifier().notify(alert("red"))
        fanout = FanoutNotifier(ConsoleNotifier())
        with redirect_stderr(io.StringIO()):
            fanout.notify(alert("red"), alert_id=7)


if __name__ == "__main__":
    unittest.main()
