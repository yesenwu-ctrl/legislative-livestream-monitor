"""CLI: python -m monitor --url <youtube> | --file <path> | --text-file <path>"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .extract import NameRoster
from .keywords import load_keywords
from .pipeline import (
    DEFAULT_MODEL,
    Transcriber,
    pcm_chunks_from_file,
    pcm_chunks_from_url,
    run_pipeline,
    run_text_file,
)
from .gchat import GChatClient, GChatNotifier, load_webhook_url
from .line import LineConfig, LineConfigError, LineNotifier, load_token
from .notify import ConsoleNotifier, FanoutNotifier
from .storage import Store

ROOT = Path(__file__).resolve().parent.parent


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="monitor",
        description="立法院直播即時轉錄監測（原型 v5：主控台提醒＋LINE 推播）",
    )
    src = p.add_mutually_exclusive_group(required=False)
    src.add_argument("--url", help="YouTube 直播或重播連結")
    src.add_argument("--file", help="本機音訊/影片檔（例如下載好的重播）")
    src.add_argument("--text-file",
                     help="已轉錄文字檔（測試提醒層用，不經 ASR；"
                          "行首可用 [秒] 或 秒<TAB> 標時間）")
    src.add_argument("--replay-db",
                     help="回放既有 DB 的逐字段落（不重跑 ASR；"
                          "用 --replay-session 指定 session）")
    p.add_argument("--replay-session", type=int, default=None,
                   help="--replay-db 要回放的 session id（預設最後一個）")
    p.add_argument("--chair", default="",
                   help="本場會議主席全名（例：林俊憲）；未給時讀名冊 chair／唯一召委")
    p.add_argument("--timing-log", default=None,
                   help="每動作起訖時間 CSV（identity/structured/persist_card/notify…）")
    p.add_argument("--ivod-page", default=None,
                   help="IVOD 直播單一會議頁 URL（/Live/Single/…）：啟用 IVOD "
                        "即時發言名單為身分仲裁最高優先（直播限定）")
    p.add_argument("--ivod-poll-seconds", type=float, default=60.0,
                   help="IVOD 發言名單輪詢間隔秒數（預設 60）")
    p.add_argument("--no-post-summary", action="store_true",
                   help="不自動執行會後摘要 LLM（只產 DB 與已存要點）")
    p.add_argument("--source-url", default=None,
                   help="提醒連結的來源 URL（--text-file/--file 時用，"
                        "例如對應的 YouTube 重播連結）")
    p.add_argument("--model", default=DEFAULT_MODEL,
                   help=f"mlx-whisper 模型（預設 {DEFAULT_MODEL}）")
    p.add_argument("--language", default="zh", help="轉錄語言（預設 zh）")
    p.add_argument("--db", default=str(ROOT / "monitor.db"), help="SQLite 路徑")
    p.add_argument("--keywords", default=str(ROOT / "keywords.yaml"),
                   help="關鍵詞 YAML 路徑")
    p.add_argument("--committee-roster", default=None,
                   help="委員會名單 YAML（如 economic-committee-roster.yaml："
                        "members 清單）→ committee_members 優先比對")
    p.add_argument("--legislators", default=str(ROOT / "legislators.yaml"),
                   help="立法院委員名冊 YAML（ASR 姓名校正用；不存在則不校正）")
    p.add_argument("--vad", choices=["auto", "energy", "silero"], default="auto",
                   help="切段方式：auto（預設）= 有 silero-vad 就用串流 "
                        "Silero VAD（神經網路，靜音不進 Whisper），否則能量 "
                        "VAD；energy / silero 可強制指定")
    p.add_argument("--vad-threshold", type=float, default=0.02,
                   help="能量 VAD 的 RMS 門檻上限（預設 0.02；有效門檻 ="
                        " clamp(20 秒窗口 p10×4, 0.0025, 上限)，並受"
                        " p90×0.5 夾住。音量偏高／吵雜的場次可調高，"
                        "低音量可再調低）")
    p.add_argument("--no-asr", action="store_true",
                   help="只抓音訊+切段+存檔，不轉錄（測試用）")
    p.add_argument("--max-seconds", type=float, default=None,
                   help="最多處理幾秒音訊（測試用）")
    p.add_argument("--realtime", action="store_true",
                   help="以 1x 速率讀取音訊（模擬直播；--file 模式用）")
    p.add_argument("--start-seconds", type=float, default=0.0,
                   help="從音檔第幾秒開始（--file 模式用，模擬續接）")
    p.add_argument("--latency-log", default=None,
                   help="把每則提醒的端到端延遲寫入 CSV（audio_sec,wall_ts,latency,level,member）")
    p.add_argument("--qa-pdf-dir", default=None,
                   help="為本場每則提醒產出逐字稿節錄 PDF（委員發言＋受質詢人"
                        "回應），寫入此資料夾（需 Chrome/Chromium）")
    p.add_argument("--followup-seconds", type=float, default=120.0,
                   help="提醒後多少秒內彙整「被質詢人回應」成後續訊息（0=關閉）")
    p.add_argument("--official", default="",
                   help="本場主要被質詢人（例：林宜敬 部長），顯示在提醒與摘要")
    p.add_argument("--committee", default="交通委員會",
                   help="本場會議的委員會名稱（校正委員姓名時優先比對，"
                        "預設 交通委員會）")
    p.add_argument("--time-offset", type=float, default=0.0,
                   help="YouTube 連結時間偏移秒數：切段測試時填視窗起點"
                        "（例如 B2 27:00 起切填 1620），連結 t=start+offset")
    line = p.add_argument_group("LINE 推播（README LINE 推播設計）")
    p.add_argument("--stage1", action="store_true",
                   help="三階段規格第 1 階段：不分紅黃、全部即時通報；"
                        "LINE 版只放公開事實（不含應分派/摘要）")
    p.add_argument("--gchat", action="store_true",
                   help="啟用 Google Chat 推播（主通道；webhook URL 由 "
                        "Keychain gchat-webhook-url 或 GCHAT_WEBHOOK_URL 讀取）")
    p.add_argument("--gchat-dry-run", action="store_true",
                   help="Google Chat 乾跑（只印 payload 不送）")
    line.add_argument("--line", action="store_true",
                      help="啟用 LINE 推播（紅→群組即時、黃→個人每小時彙整、"
                           "綠→不推）")
    line.add_argument("--line-dry-run", action="store_true",
                      help="只組訊息並印出，不呼叫 LINE API（不需 token）")
    line.add_argument("--line-group-id", default="",
                      help="紅色提醒的群組 ID（邀請官方帳號入群後取得）")
    line.add_argument("--line-user-id", default="",
                      help="黃色彙整的個人 user ID")
    line.add_argument("--line-token-command", default=None,
                      help="取得 channel access token 的指令"
                           "（預設讀環境變數／.env／Keychain，不印出）")
    line.add_argument("--line-keychain-service", default="pi-line-channel-token",
                      help="Keychain 服務名稱（預設 pi-line-channel-token）")
    line.add_argument("--line-digest-minutes", type=float, default=60.0,
                      help="黃色彙整間隔分鐘數（預設 60）")
    line.add_argument("--line-quota-warn", type=int, default=150,
                      help="本月推播達此則數時提醒（免費額度 200）")
    line.add_argument("--line-endpoint", default=None,
                      help="覆寫 push endpoint（測試用 mock server）")
    p.add_argument("--screen-id", dest="screen_id", action="store_true",
                   default=True,
                   help="影像截圖輔助辨識質詢者（預設開；--file/--url 有"
                        "影片來源時每 3 秒 OCR 發言登記表紅底列，與唱名"
                        "仲裁，衝突標待核對。需 ffmpeg+tesseract chi_tra）")
    p.add_argument("--no-screen-id", dest="screen_id", action="store_false",
                   help="關閉影像截圖輔助辨識")
    p.add_argument("--screen-interval", type=float, default=3.0,
                   help="畫面截圖辨識間隔秒數（預設 3）")
    p.add_argument("--screen-video", default=None,
                   help="影像輔助來源（YouTube 國會頻道直播/回放；音源"
                        "IVOD 為主、影像 YT 輔助。給定時改讀左右姓名條"
                        "+牆鐘對齊，未給定用主來源登記表紅格）")
    p.add_argument("--screen-offset", type=float, default=None,
                   help="影像時間 = 音訊時間 + 秒數（未給定時：同一檔案／"
                        "同一 URL 視為 0；不同來源請改用 --audio-wall-start）")
    p.add_argument("--audio-wall-start", default=None,
                   help="音訊 t=0 的牆鐘時間 HH:MM:SS（IVOD 音源搭配 YT "
                        "影像時，由影像牆鐘自動求時間偏移）")
    p.add_argument("--punctuate", action="store_true",
                   help="提醒段落顯示前用 LLM 只加標點（約 1–3 秒/則；"
                        "改字就退回原文+句號。原文 DB 不變）")
    p.add_argument("--meeting-type", choices=["committee", "plenary", "budget"],
                   default="committee",
                   help="會議模式：committee（預設）／plenary（院會）／budget（預算審查）")
    p.add_argument("--plenary-config", default=str(ROOT / "plenary-mode.yaml"))
    p.add_argument("--plenary-out-dir", default=None)
    p.add_argument("--budget-config", default=str(ROOT / "budget-mode.yaml"))
    p.add_argument("--budget-out-dir", default=None)
    p.add_argument("--no-filter", action="store_true")
    p.add_argument("--initial-stage", default=None)
    p.add_argument("--plenary-no-llm", action="store_true")
    p.add_argument("--plenary-heartbeat", type=float, default=60.0)
    p.add_argument("--no-structured", dest="structured", action="store_false",
                   help="關閉【質詢重點】【受質詢人回應】的 LLM 結構化摘錄"
                        "（預設開啟；Ollama 失敗自動退回規則摘錄）")
    line.add_argument("--line-meeting", default="",
                      help="卡片標題的會議名稱（例如 交通委員會 115/11/18）")
    # v4: --hotwords-prompt removed. Per-segment hotword
    # initial_prompt replaced real speech with echo (v3 B2 32:42)
    # and, with the echo filter on, cleared a real 15s segment
    # wholesale. Proper nouns: corrections + fuzzy matching.
    return p


def validate_args(parser: argparse.ArgumentParser, args) -> None:
    if args.vad == "silero":
        from .segment import silero_available
        if not silero_available():
            parser.error("--vad silero 需要 silero-vad（含 torch）；"
                         "安裝：pip install silero-vad。"
                         "未安裝時請用 --vad energy，不會靜默降級")
    if not any((getattr(args, k, None) for k in
                ("url", "file", "text_file", "replay_db"))):
        parser.error("需指定 --url、--file、--text-file 或 --replay-db 之一")
    if args.replay_db and (args.max_seconds is not None):
        parser.error("--replay-db 不支援 --max-seconds（不會靜默忽略）")
    if args.text_file and args.max_seconds is not None:
        parser.error("--text-file 不支援 --max-seconds（不會靜默忽略）")
    if args.text_file and args.no_asr:
        parser.error("--text-file 本來就不經 ASR，請勿加 --no-asr")
    if args.time_offset < 0:
        parser.error("--time-offset 不可為負數")
    if args.audio_wall_start is not None:
        from .name_strip import parse_wall_clock
        if parse_wall_clock(args.audio_wall_start) is None:
            parser.error("--audio-wall-start 格式須為 HH:MM:SS")
        if args.screen_offset is not None:
            parser.error("--audio-wall-start 與 --screen-offset 請擇一")
    if args.screen_offset is not None and not args.screen_video:
        parser.error("--screen-offset 需搭配 --screen-video")
    if args.audio_wall_start is not None and not args.screen_video:
        parser.error("--audio-wall-start 需搭配 --screen-video")
    if (args.line_group_id or args.line_user_id) and not (
            args.line or args.line_dry_run):
        parser.error("--line-group-id/--line-user-id 需搭配 --line 或 "
                     "--line-dry-run")


def build_notifier(args, store):
    """Console always; LINE when --line/--line-dry-run is given;
    Google Chat when --gchat/--gchat-dry-run is given."""
    console = ConsoleNotifier()
    gchat_notifier = None
    if getattr(args, "gchat", False) or getattr(args, "gchat_dry_run", False):
        url = "" if args.gchat_dry_run else load_webhook_url()
        client = GChatClient(url, dry_run=bool(args.gchat_dry_run))
        gchat_notifier = GChatNotifier(client, meeting=args.line_meeting,
                                       store=store)
    if not (args.line or args.line_dry_run):
        if gchat_notifier is not None:
            return FanoutNotifier(console, gchat_notifier), None, gchat_notifier
        return console, None, None
    if not (args.line_group_id or args.line_user_id):
        raise LineConfigError(
            "啟用 LINE 需 --line-group-id（紅色→群組）或 --line-user-id"
            "（黃色彙整→個人）")
    token = ""
    if not args.line_dry_run:
        token = load_token(args.line_token_command,
                           keychain_service=args.line_keychain_service)
        if not token:
            raise LineConfigError(
                "找不到 channel access token：請設 LINE_CHANNEL_ACCESS_TOKEN、"
                "專案 .env，或存到 Keychain"
                f"（security add-generic-password -s {args.line_keychain_service}"
                " -a $USER -w）")
    config = LineConfig(group_id=args.line_group_id,
                        user_id=args.line_user_id, token=token,
                        digest_minutes=args.line_digest_minutes,
                        quota_warn=args.line_quota_warn,
                        dry_run=args.line_dry_run,
                        stage1=bool(getattr(args, "stage1", False)))
    if args.line_endpoint:
        config.endpoint = args.line_endpoint
    notifier = LineNotifier(config, store=store, meeting=args.line_meeting)
    if gchat_notifier is not None:
        return (FanoutNotifier(console, notifier, gchat_notifier),
                notifier, gchat_notifier)
    return FanoutNotifier(console, notifier), notifier, None


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    validate_args(parser, args)
    keywords = load_keywords(args.keywords)
    roster = None
    if Path(args.legislators).exists():
        roster = NameRoster.load(args.legislators,
                                 committee=args.committee)
        cr = getattr(args, "committee_roster", None)
        if cr and Path(cr).exists():
            import yaml as _yaml
            _d = _yaml.safe_load(Path(cr).read_text(encoding="utf-8")) or {}
            _m = [str(x) for x in (_d.get("members") or []) if x]
            if _m:
                roster.committee_members = _m
            _conv = [str(x) for x in (_d.get("conveners") or []) if x]
            if _conv:
                roster.chairs = _conv
            _chair = str(_d.get("chair") or "").strip()
            if _chair:
                roster.chair = _chair
            elif len(_conv) == 1:
                roster.chair = _conv[0]
    if getattr(args, "chair", ""):
        if roster is None:
            roster = NameRoster([], [], [])
        roster.chair = args.chair.strip()
    store = Store(args.db)
    source = (args.url or args.file or args.text_file or
              f"replay:{args.replay_db}")
    is_replay = bool(getattr(args, "replay_db", None))
    session_id = store.start_session(
        source, model=None if (args.no_asr or args.text_file or is_replay)
        else args.model)
    print(f"session #{session_id} 來源：{source}  DB：{args.db}")
    try:
        built = build_notifier(args, store)
    except LineConfigError as exc:
        print(f"錯誤：{exc}", file=sys.stderr)
        store.close()
        return 2
    notifier, line_notifier, gchat_notifier = (
        built if isinstance(built, tuple) else (built, None, None))

    plenary_session = None
    if getattr(args, "meeting_type", "committee") == "budget":
        from .budget_review import BudgetConfig, BudgetReviewSession
        from datetime import datetime as _dt
        bcfg = BudgetConfig.load(args.budget_config)
        out_dir = (Path(args.budget_out_dir) if args.budget_out_dir
                   else Path("outputs") /
                   f"budget-{_dt.now().strftime('%Y%m%d-%H%M%S')}")
        gsend = gchat_notifier.client.send if gchat_notifier is not None else None
        lsend = None
        ltarget = ""
        if line_notifier is not None and line_notifier.config.enabled:
            lcfg = line_notifier.config
            ltarget = lcfg.target_for("red") or lcfg.group_id or lcfg.user_id
            lclient = line_notifier.client
            def lsend(text, _c=lclient, _t=ltarget):
                return _c.push(_t, [{"type": "text", "text": text[:4900]}])
        plenary_session = BudgetReviewSession(
            bcfg, store=store, session_id=session_id,
            gchat_send=gsend, line_send=lsend, line_target=ltarget,
            out_dir=out_dir,
            source_url=(args.source_url or args.url or args.file
                        or args.text_file or ""),
            video_url=(args.source_url or args.url or args.screen_video or ""),
            meeting=args.line_meeting or "交通委員會預算審查",
            heartbeat_seconds=args.plenary_heartbeat)
        plenary_session.heartbeat(force=True)
        print(f"[預算審查] 輸出={out_dir} 主機關={bcfg.primary_agency}")
    elif getattr(args, "meeting_type", "committee") == "plenary":
        from .plenary import (PlenaryConfig, PlenarySession, STAGE_LABELS,
                              format_hms)
        from datetime import datetime as _dt
        pcfg = PlenaryConfig.load(args.plenary_config)
        out_dir = (Path(args.plenary_out_dir) if args.plenary_out_dir
                   else Path("outputs") /
                   f"plenary-{_dt.now().strftime('%Y%m%d-%H%M%S')}")
        gsend = gchat_notifier.client.send if gchat_notifier is not None else None
        plenary_session = PlenarySession(
            pcfg, gchat_send=gsend, out_dir=out_dir,
            source_url=(args.source_url or args.url or args.file
                        or args.text_file or ""),
            video_url=(args.source_url or args.url or args.screen_video or ""),
            no_filter=True if args.no_filter else None,
            enable_llm=not args.plenary_no_llm,
            heartbeat_seconds=args.plenary_heartbeat)
        if args.initial_stage:
            st = args.initial_stage
            plenary_session.stage_gate.current = st
            notice = f"【階段】{STAGE_LABELS.get(st, st)}開始 00:00:00（開播時段）"
            plenary_session.send_text(notice)
        plenary_session.heartbeat(force=True)
    replay_rows = None
    ivod_client = None
    if getattr(args, "ivod_page", None):
        from .ivod_speech import make_ivod_client_from_page
        ivod_client = make_ivod_client_from_page(
            args.ivod_page, poll_interval=args.ivod_poll_seconds)
        if ivod_client is not None:
            print("IVOD 發言名單：已啟用（最高身分仲裁優先）")
    try:
        if is_replay:
            import sqlite3 as _sqlite3
            con = _sqlite3.connect(args.replay_db)
            sid_rep = args.replay_session
            if sid_rep is None:
                row = con.execute(
                    "SELECT id FROM sessions ORDER BY id DESC LIMIT 1").fetchone()
                sid_rep = row[0] if row else 1
            replay_rows = con.execute(
                "SELECT start_sec, end_sec, text FROM segments"
                " WHERE session_id = ? AND text != '' ORDER BY start_sec",
                (sid_rep,)).fetchall()
            con.close()
            print(f"回放 DB：{args.replay_db} session={sid_rep} "
                  f"段落 {len(replay_rows)} 段（不重跑 ASR）")
            if not replay_rows:
                raise RuntimeError(f"回放 DB 無逐字段落：{args.replay_db}")
            transcriber = None
            chunks = iter([])
            screen_tracker = None
            if args.screen_id and args.screen_video:
                from .name_strip import NameStripTracker, parse_wall_clock
                audio_wall_start = (parse_wall_clock(args.audio_wall_start)
                                    if args.audio_wall_start else None)
                screen_tracker = NameStripTracker(
                    args.screen_video,
                    legislators=(getattr(roster, "committee_members", None)
                                 or getattr(roster, "all_members", None)
                                 or []),
                    officials=getattr(roster, "officials", None) or [],
                    interval=args.screen_interval,
                    screen_offset=(args.screen_offset
                                   if args.screen_offset is not None else 0.0),
                    audio_wall_start=audio_wall_start)
            stats = run_pipeline(
                chunks, keywords=keywords, store=store,
                session_id=session_id,
                source_url=args.source_url or args.url,
                transcriber=transcriber, vad="energy",
                time_offset=args.time_offset, notifier=notifier,
                roster=roster, latency_log=args.latency_log,
                official=args.official,
                followup_seconds=args.followup_seconds,
                structured=args.structured, punctuate=args.punctuate,
                plenary=plenary_session,
                screen_tracker=screen_tracker, ivod_client=ivod_client,
                timing_log=args.timing_log, replay_segments=replay_rows)
        elif args.text_file:
            stats = run_text_file(plenary=plenary_session,
                                  path=args.text_file, keywords=keywords,
                                  store=store, session_id=session_id,
                                  source_url=args.source_url,
                                  time_offset=args.time_offset,
                                  notifier=notifier, roster=roster,
                                  latency_log=args.latency_log,
                                  official=args.official)
        else:
            transcriber = None
            if not args.no_asr:
                transcriber = Transcriber(
                    model=args.model, language=args.language,
                    hotwords=keywords.hotwords)
            vad = args.vad
            if vad == "auto":
                from .segment import silero_available
                if silero_available():
                    vad = "silero"
                else:
                    vad = "energy"
                    print("silero-vad 未安裝 → 降級使用能量 VAD（--vad energy）",
                          file=sys.stderr)
            chunks = (pcm_chunks_from_url(args.url) if args.url
                      else pcm_chunks_from_file(args.file,
                                                realtime=args.realtime,
                                                start_seconds=args.start_seconds))
            screen_tracker = None
            strip_video = args.screen_video
            # 姓名條預設開：YouTube 來源本身就是國會頻道 overlay；
            # 影片檔若沒指定 --screen-video 也以同檔取姓名條
            if (not strip_video and args.screen_id and args.url):
                strip_video = args.url
            if (not strip_video and args.screen_id and args.file
                    and Path(args.file).suffix.lower() in
                    (".mp4", ".mkv", ".webm", ".mov", ".ts")):
                strip_video = args.file
            if args.screen_id and strip_video:
                # v14 影像新模式：YT 左右姓名條＋牆鐘對齊 IVOD 音源
                from .name_strip import NameStripTracker, parse_wall_clock
                screen_offset = args.screen_offset
                if screen_offset is None:
                    same_file = bool(
                        args.file and
                        Path(strip_video).resolve()
                        == Path(args.file).resolve())
                    same_url = bool(args.url
                                    and args.url == strip_video)
                    if same_file or same_url:
                        screen_offset = 0.0
                audio_wall_start = (parse_wall_clock(args.audio_wall_start)
                                    if args.audio_wall_start else None)
                is_live = bool(args.url and (".m3u8" in args.url
                                             or "youtube.com" in args.url
                                             or "youtu.be" in args.url))
                if (plenary_session is not None
                        and getattr(args, "meeting_type", "") == "plenary"):
                    pcfg = plenary_session.cfg
                    dg = [str(v) for r in (pcfg.director_generals or {}).values()
                          if isinstance(r, dict) for v in r.values()]
                    screen_tracker = NameStripTracker(
                        strip_video,
                        legislators=(getattr(roster, "all_members", None) or []),
                        officials=pcfg.officials_names + dg,
                        interval=args.screen_interval,
                        screen_offset=screen_offset,
                        audio_wall_start=audio_wall_start,
                        layout="plenary",
                        crops=(pcfg.crops.get("plenary") or {}),
                        stage_ocr=True,
                        stage_box=pcfg.crops.get("stage_label"),
                        subtitle_box=pcfg.crops.get("subtitles"),
                        live=is_live,
                        left_title_map=pcfg.left_title_map())
                else:
                    screen_tracker = NameStripTracker(
                        strip_video,
                        legislators=(getattr(roster, "committee_members", None)
                                     or getattr(roster, "all_members", None)
                                     or []),
                        officials=getattr(roster, "officials", None) or [],
                        interval=args.screen_interval,
                        screen_offset=screen_offset,
                        audio_wall_start=audio_wall_start, live=is_live)
            elif args.screen_id:
                from .screen_tracker import ScreenTracker
                screen_tracker = ScreenTracker(
                    args.file or args.url, roster=roster,
                    interval=args.screen_interval)
            stats = run_pipeline(
                chunks, keywords=keywords, store=store,
                session_id=session_id,
                source_url=args.source_url or args.url,
                transcriber=transcriber, vad=vad,
                vad_threshold=args.vad_threshold,
                max_seconds=args.max_seconds,
                time_offset=args.time_offset,
                notifier=notifier,
                roster=roster,
                latency_log=args.latency_log,
                official=args.official,
                followup_seconds=args.followup_seconds,
                structured=args.structured,
                punctuate=args.punctuate,
                screen_tracker=screen_tracker,
                ivod_client=ivod_client,
                timing_log=args.timing_log,
                plenary=plenary_session,
            )
    except KeyboardInterrupt:
        print("\n已停止。")
        stats = store.counts(session_id)
    except (RuntimeError, ImportError) as exc:
        print(f"錯誤：{exc}", file=sys.stderr)
        return 1
    finally:
        flush = getattr(notifier, "flush", None)
        if callable(flush):
            flush()
        if plenary_session is not None:
            try:
                plenary_session.flush()
                print(f"[模式] 已寫出：{plenary_session.out_dir}")
            except Exception as exc:
                print(f"[警告] 模式收尾失敗：{exc!r}", file=sys.stderr)
        # 會後彙整自動觸發（第2階段）：主流程結束必產出，不需人工另跑
        try:
            from .turn_summary import (update_alert_summaries, load_alert_rows,
                                       build_combined_md)
            if not getattr(args, "no_post_summary", False):
                update_alert_summaries(store, session_id)
            rows = load_alert_rows(store, session_id)
            out_dir = Path("data/summaries"); out_dir.mkdir(parents=True, exist_ok=True)
            md_path = out_dir / f"質詢重點彙整-session{session_id}.md"
            md_path.write_text(build_combined_md(rows, args.line_meeting or "會議彙整"),
                               encoding="utf-8")
            print(f"會後彙整：{len(rows)} 則 → {md_path}")
            if line_notifier is not None and rows:
                line_notifier.notify_text(
                    f"【會後彙整完成】{args.line_meeting} 共 {len(rows)} 則質詢重點，"
                    f"彙整檔已產出。")
        except Exception as exc:
            import sys as _sys
            print(f"[警告] 會後彙整失敗：{exc!r}", file=_sys.stderr)
        if args.qa_pdf_dir:
            from .qa_pdf import generate_for_session
            made = generate_for_session(store, session_id, args.line_meeting,
                                        Path(args.qa_pdf_dir))
            print(f"逐字稿 PDF：{len(made)} 份 → {args.qa_pdf_dir}")
        if gchat_notifier is not None:
            gc = gchat_notifier.client
            print(f"Google Chat：送出 {gc.sent} 則、失敗 {gc.failed} 則"
                  f"（未設定 webhook 時為 0）")
        if line_notifier is not None:
            client = line_notifier.client
            label = "乾跑" if args.line_dry_run else "送出"
            print(f"LINE：{label} {client.sent} 則、失敗 {client.failed} 則、"
                  f"本月累計 {store.line_quota_count()} 則"
                  f"（綠色不推 {line_notifier.skipped} 則）")
        store.close()

    print(f"\n完成：{stats['segments']} 個語音段、{stats['alerts']} 則提醒，"
          f"已存入 {args.db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
