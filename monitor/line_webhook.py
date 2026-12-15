"""一次性 webhook 接收端：取得 LINE 的 userId / groupId（LINE-SETUP.md §3）。

用途與邊界：
- 僅用於「取得 ID」這一步；拿到後就關閉 tunnel 與 webhook（日常推播
  是 push API，不需要 webhook）。
- 以 Channel secret 驗證 `X-Line-Signature`（HMAC-SHA512, base64）；
  驗證失敗一律 401 並丟棄，不記錄內容。
- 只從事件取 `source.type` / `source.userId` / `source.groupId`，
  不記錄訊息文字、不記錄 display name、不記錄 token。
- 寫入 `.env` 只補 `LINE_USER_ID=` / `LINE_GROUP_ID=` 兩行（權限 600）。

執行：
    python -m monitor.line_webhook --port 8080 --env-file .env
    # 另一個終端：cloudflared tunnel --url http://localhost:8080
    # 把 https 網址填到 Developers Console 的 Webhook URL → Verify
"""
from __future__ import annotations

import argparse
import base64
import subprocess
import hashlib
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SECRET_ENV = "LINE_CHANNEL_SECRET"
DEFAULT_KEYCHAIN_SECRET = "pi-line-channel-secret"


def load_secret(env_file: Path | None = None,
                keychain_service: str = DEFAULT_KEYCHAIN_SECRET) -> str:
    """Channel secret 來源：環境變數 → .env → macOS Keychain。

    找不到就報錯（不印出值）。Keychain 是建議的位置（不進 git、不進 .env）。"""
    secret = os.environ.get(SECRET_ENV, "").strip()
    if secret:
        return secret
    path = env_file or Path.cwd() / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(f"{SECRET_ENV}="):
                value = line.split("=", 1)[1].strip().strip('"').strip("'")
                if value:
                    return value
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", keychain_service, "-w"],
            capture_output=True, text=True, timeout=10)
        secret = (out.stdout or "").strip()
        if out.returncode == 0 and secret:
            return secret
    except (OSError, subprocess.SubprocessError):
        pass
    raise RuntimeError(
        f"找不到 {SECRET_ENV}：請存在 Keychain（security "
        f"add-generic-password -s {keychain_service} -a $USER -w）、"
        "環境變數或 .env（不要貼到聊天室）")


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    """LINE 規格：HMAC-SHA256(body, channel secret) 的 base64（44 字元）。

    SHA512 版本一併接受，僅為相容早期文件筆誤（LINE-SETUP.md 曾寫 512）。"""
    if not signature or not secret:
        return False
    for algo in (hashlib.sha256, hashlib.sha512):
        digest = hmac.new(secret.encode("utf-8"), body, algo).digest()
        expected = base64.b64encode(digest).decode("ascii")
        if hmac.compare_digest(expected, signature):
            return True
    return False


def extract_ids(payload: dict) -> dict:
    """只抽 source 識別欄位，其餘一律不碰。"""
    found: dict[str, str] = {}
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        source = event.get("source") or {}
        if not isinstance(source, dict):
            continue
        if source.get("userId"):
            found["userId"] = str(source["userId"])
        if source.get("groupId"):
            found["groupId"] = str(source["groupId"])
        if source.get("type"):
            found.setdefault("type", str(source["type"]))
    return found


def write_env(ids: dict, env_file: Path) -> list[str]:
    """把 LINE_USER_ID / LINE_GROUP_ID 補進 .env（不覆蓋其他行）。"""
    mapping = {"userId": "LINE_USER_ID", "groupId": "LINE_GROUP_ID"}
    lines = (env_file.read_text(encoding="utf-8").splitlines()
             if env_file.exists() else [])
    updated: list[str] = []
    for key, env_key in mapping.items():
        if key not in ids:
            continue
        entry = f"{env_key}={ids[key]}"
        for i, line in enumerate(lines):
            if line.startswith(f"{env_key}="):
                lines[i] = entry
                break
        else:
            lines.append(entry)
        updated.append(env_key)
    env_file.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    try:
        env_file.chmod(0o600)
    except OSError:
        pass
    return updated


def mask(value: str, keep: int = 4) -> str:
    """回報用遮蔽：只留尾碼。"""
    return ("…" + value[-keep:]) if len(value) > keep else "…"


class WebhookHandler(BaseHTTPRequestHandler):
    secret = ""
    env_file: Path = Path(".env")
    log_path: Path | None = None

    def _read_body(self) -> bytes:
        """支援一般與 chunked 傳輸（tunnel 可能改寫）。"""
        encoding = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in encoding:
            chunks = []
            while True:
                line = self.rfile.readline().strip()
                size = int(line.split(b";")[0] or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(chunks)
        length = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(length) if length else b""

    def do_POST(self):  # noqa: N802
        body = self._read_body()
        signature = self.headers.get("X-Line-Signature", "")
        if not verify_signature(body, signature, self.secret):
            print(f"[webhook] 簽章不符，丟棄（body {len(body)} bytes, "
                  f"sig {len(signature)} chars）", file=sys.stderr)
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b"invalid signature")
            return
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_response(400)
            self.end_headers()
            return
        ids = extract_ids(payload)
        updated = write_env(ids, self.env_file) if ids else []
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")
        if not ids:
            return
        summary = {"type": ids.get("type"),
                   "userId": mask(ids["userId"]) if "userId" in ids else None,
                   "groupId": mask(ids["groupId"]) if "groupId" in ids else None,
                   "updated": updated}
        print(f"[webhook] {json.dumps(summary, ensure_ascii=False)}",
              file=sys.stderr)
        if self.log_path:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(summary, ensure_ascii=False) + "\n")

    def log_message(self, *args):  # 不把 URL/請求細節寫進 log
        pass


def make_server(port: int, secret: str, env_file: Path,
                log_path: Path | None = None,
                host: str = "127.0.0.1") -> ThreadingHTTPServer:
    handler = type("BoundWebhookHandler", (WebhookHandler,),
                   {"secret": secret, "env_file": env_file,
                    "log_path": log_path})
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="monitor.line_webhook",
        description="一次性 LINE webhook 接收端：取得 userId / groupId 後即關閉")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--secret", default=None,
                        help="channel secret（預設讀環境變數/.env/Keychain）")
    parser.add_argument("--secret-keychain-service",
                        default=DEFAULT_KEYCHAIN_SECRET,
                        help=f"Keychain 服務名稱（預設 {DEFAULT_KEYCHAIN_SECRET}）")
    parser.add_argument("--capture-log", default=None,
                        help="收到的 ID 摘要寫入此檔（只含遮蔽後尾碼）")
    args = parser.parse_args(argv)
    try:
        secret = args.secret or load_secret(
            Path(args.env_file), keychain_service=args.secret_keychain_service)
    except RuntimeError as exc:
        print(f"錯誤：{exc}", file=sys.stderr)
        return 2
    server = make_server(args.port, secret, Path(args.env_file),
                         Path(args.capture_log) if args.capture_log else None,
                         args.host)
    print(f"webhook 接收端啟動：http://{args.host}:{args.port}  "
          f"（簽章驗證：開；只取 source.userId / source.groupId）",
          file=sys.stderr)
    print("取得 ID 後請關閉 tunnel 並在 Developers Console 停用 webhook。",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止 webhook 接收端。", file=sys.stderr)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
