#!/usr/bin/env python3
"""立法院直播監聽狀態 UI（stdlib only，無外部依賴）。

讀取 SQLite（segments/alerts/line_pushes/gchat_pushes）、run.log、
heartbeat.log（院會模式）與 monitor 程序狀態，提供：
- 監聽狀態：程序存活、會議、來源、階段、ASR 段數、最後更新
- 通知資訊卡做成狀況：已產生卡片列表、Google Chat／LINE 各自送出狀態、
  最新逐字稿、log 尾端
用法：
  python scripts/status_ui.py --db data/20261228-交通.db \
      --log outputs/20261228-交通/run.log --port 8790
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEFAULT_KEYWORDS = ["數位產業署", "數產署", "數位發展部", "數發部"]


def _fmt_ts(ts: float | None) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def _fmt_sec(sec: float) -> str:
    t = int(sec)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def _pending_path(args) -> Path:
    base = Path(args.out_dir) if getattr(args, "out_dir", None) else Path(args.db).resolve().parent
    return base / "pending_cards.json"


def load_pending(args) -> list[dict]:
    p = _pending_path(args)
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_pending(args, items: list[dict]) -> None:
    p = _pending_path(args)
    p.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


def _monitor_procs() -> list[int]:
    try:
        out = subprocess.run(["pgrep", "-f", "python.*-m monitor"],
                             capture_output=True, text=True, timeout=5)
        return [int(x) for x in out.stdout.split() if x.strip().isdigit()]
    except Exception:
        return []


_FRAME_LOCK = threading.Lock()
_FRAME_LAST = {"ts": 0.0, "path": None, "err": ""}


def _frame_source(args) -> str:
    src = getattr(args, "frame_source", "") or ""
    if src.startswith("/tmp/") and Path(src).exists():
        return Path(src).read_text(encoding="utf-8").strip()
    return src


def capture_frame(args, force: bool = False) -> tuple[Path | None, str]:
    """UI 顯示監聽影格：優先用監聽程式剛 OCR 的最新影格（零延遲、同步），
    過舊才自行抓格（並用 -live_start_index -1 貼近直播最新點）。"""
    with _FRAME_LOCK:
        now = time.time()
        shared = Path("/tmp/monitor_latest_frame.jpg")
        if shared.exists() and shared.stat().st_size > 2000:
            # 直接用監聽程式最新 OCR 影格（不阻塞；stale 也先顯示，UI 標示影格時間）
            return shared, ""
        out = Path(f"/tmp/status_ui_frame_{args.port}.jpg")
        if (not force and _FRAME_LAST["path"] == str(out)
                and out.exists() and now - _FRAME_LAST["ts"] < 2.5):
            return out, _FRAME_LAST["err"]
        src = _frame_source(args)
        if not src:
            _FRAME_LAST.update(ts=now, path=None, err="未設定 --frame-source")
            return None, "未設定影像來源"
        from shutil import which
        ffmpeg = which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
        cmd = [ffmpeg, "-y", "-v", "error", "-rw_timeout", "6000000",
               "-i", src, "-frames:v", "1", "-q:v", "3", str(out)]
        try:
            subprocess.run(cmd, capture_output=True, timeout=8)
            ok = out.exists() and out.stat().st_size > 2000
        except Exception as exc:
            _FRAME_LAST.update(ts=now, path=None, err=repr(exc))
            return None, repr(exc)
        if not ok:
            _FRAME_LAST.update(ts=now, path=None, err="抓格失敗")
            return None, "抓格失敗"
        _FRAME_LAST.update(ts=now, path=str(out), err="")
        return out, ""


def collect_status(args) -> dict:
    now = time.time()
    data: dict = {
        "now": now, "meeting": args.meeting,
        "pids": _monitor_procs(),
        "db": args.db, "log": args.log,
        "updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    data["running"] = bool(data["pids"])
    data["youtube_id"] = getattr(args, "youtube_id", "") or ""
    data["layout"] = getattr(args, "layout", "committee") or "committee"
    data["frame_available"] = bool(_frame_source(args))
    for v in (getattr(args, "video_url", "") or "",):
        if v:
            data["video_url"] = v
    pending = load_pending(args)
    fsm = [x for x in pending if x.get("kind") == "fsm_ruling_card"]
    data["pending_cards"] = [x for x in pending
                             if x.get("status", "pending") == "pending"]
    data["sent_pending"] = [x for x in pending
                            if x.get("status") == "sent"][-10:]
    data["fsm_cards"] = [x for x in fsm
                         if x.get("status", "pending") == "pending"]
    # 議程群組進度（由 FSM 卡推得已完成群組）
    groups_done = []
    for x in pending:
        if x.get("status") == "sent" and x.get("case_no"):
            groups_done.append(x["case_no"])
    data["groups_done"] = groups_done
    # --- log / heartbeat tail ---
    log_path = Path(args.log)
    data["log_tail"] = (log_path.read_text(encoding="utf-8", errors="replace")
                        .splitlines()[-30:] if log_path.exists() else [])
    hb_path = Path(args.heartbeat) if args.heartbeat else None
    if hb_path and hb_path.exists():
        lines = hb_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        data["heartbeat_tail"] = lines[-5:]
        if lines:
            last = lines[-1]
            for part in last.split():
                if part.startswith("stage="):
                    data["stage"] = part.split("=", 1)[1]
                if part.startswith("cards_sent="):
                    data["cards_sent_hb"] = int(part.split("=", 1)[1])
                if part.startswith("hints_sent="):
                    data["hints_sent_hb"] = int(part.split("=", 1)[1])
    # --- DB ---
    dbp = Path(args.db)
    data.update({"sessions": [], "segments": [], "alerts": [],
                 "line_pushes": [], "gchat_pushes": [],
                 "counts": {"segments": 0, "alerts": 0},
                 "status_counts": {}})
    if not dbp.exists():
        return data
    try:
        conn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=3)
        conn.row_factory = sqlite3.Row
        data["sessions"] = [dict(r) for r in conn.execute(
            "SELECT id, source, started_at, model FROM sessions ORDER BY id DESC LIMIT 3")]
        data["counts"]["segments"] = conn.execute(
            "SELECT COUNT(*) FROM segments").fetchone()[0]
        data["counts"]["alerts"] = conn.execute(
            "SELECT COUNT(*) FROM alerts").fetchone()[0]
        segs = conn.execute(
            "SELECT start_sec, member, level, text, suspect_hallucination"
            " FROM segments ORDER BY id DESC LIMIT 12").fetchall()
        data["segments"] = [dict(r) for r in segs]
        if segs:
            data["last_segment_ts"] = _fmt_sec(segs[0]["start_sec"])
        # 卡片加上兩通道狀態
        alerts = conn.execute(
            "SELECT id, start_sec, level, keywords, divisions, text, member,"
            " request, deadline, summary, source FROM alerts"
            " ORDER BY id DESC LIMIT 50").fetchall()
        line_rows = conn.execute(
            "SELECT alert_id, status, error, sent_at FROM line_pushes"
            " ORDER BY id DESC LIMIT 200").fetchall()
        gchat_rows = conn.execute(
            "SELECT alert_id, status, error, sent_at FROM gchat_pushes"
            " ORDER BY id DESC LIMIT 200").fetchall()
        data["line_pushes"] = [dict(r) for r in line_rows[:20]]
        data["gchat_pushes"] = [dict(r) for r in gchat_rows[:20]]
        line_by: dict[int, str] = {}
        for r in line_rows:
            if r["alert_id"] is not None and r["alert_id"] not in line_by:
                line_by[r["alert_id"]] = r["status"]
        gc_by: dict[int, str] = {}
        for r in gchat_rows:
            if r["alert_id"] is not None and r["alert_id"] not in gc_by:
                gc_by[r["alert_id"]] = r["status"]
        out = []
        for a in alerts:
            d = dict(a)
            try:
                d["keywords"] = json.loads(d["keywords"] or "[]")
            except Exception:
                d["keywords"] = []
            try:
                d["divisions"] = json.loads(d["divisions"] or "[]")
            except Exception:
                d["divisions"] = []
            d["time"] = _fmt_sec(d["start_sec"])
            d["line_status"] = line_by.get(d["id"], "—")
            d["gchat_status"] = gc_by.get(d["id"], "—")
            out.append(d)
        data["alerts"] = out
        sc: dict[str, int] = {}
        for r in line_rows:
            sc[f"line:{r['status']}"] = sc.get(f"line:{r['status']}", 0) + 1
        for r in gchat_rows:
            sc[f"gchat:{r['status']}"] = sc.get(f"gchat:{r['status']}", 0) + 1
        data["status_counts"] = sc
        try:
            data["line_quota"] = conn.execute(
                "SELECT month, count FROM line_quota ORDER BY month DESC LIMIT 1"
            ).fetchone()
            data["line_quota"] = dict(data["line_quota"]) if data["line_quota"] else None
        except Exception:
            data["line_quota"] = None
        conn.close()
    except Exception as exc:
        data["db_error"] = repr(exc)
    # plenary files if present
    for name in ("cards.md", "instant_hints.md"):
        p = Path(args.out_dir) / name if args.out_dir else None
        if p and p.exists():
            data[name] = p.read_text(encoding="utf-8", errors="replace")[:8000]
    return data


HTML = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>立法院監聽狀態</title>
<style>
:root{--bg:#0e1116;--card:#171c24;--line:#262e3a;--txt:#e6edf3;--muted:#8b98a8;
--ok:#2ea043;--warn:#d29922;--bad:#f85149;--accent:#58a6ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--txt);
font:14px/1.5 -apple-system,"PingFang TC","Noto Sans TC",sans-serif}
header{padding:16px 22px;border-bottom:1px solid var(--line);display:flex;
align-items:center;gap:14px;flex-wrap:wrap;background:#11161d;position:sticky;top:0;z-index:2}
h1{font-size:17px;margin:0;font-weight:650}
.badge{padding:3px 10px;border-radius:999px;font-size:12px;font-weight:650}
.live{background:rgba(46,160,67,.18);color:#56d364;border:1px solid rgba(46,160,67,.4)}
.down{background:rgba(248,81,73,.15);color:#ff7b72;border:1px solid rgba(248,81,73,.4)}
.muted{color:var(--muted)} .mono{font-variant-numeric:tabular-nums;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
main{padding:18px 22px;max-width:1500px;margin:0 auto}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:16px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.kpi .label{color:var(--muted);font-size:12px}
.kpi .value{font-size:24px;font-weight:700;margin-top:4px}
.cols{display:grid;grid-template-columns:1.35fr .9fr;gap:16px}
@media(max-width:1000px){.cols{grid-template-columns:1fr}}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;margin-bottom:16px}
section h2{font-size:14px;margin:0;padding:10px 14px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between}
section .body{padding:12px 14px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 6px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:12px}
.card{border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:10px;background:#12171e}
.card .head{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:6px}
.tag{padding:2px 7px;border-radius:5px;font-size:11px;background:#202938;color:#c9d4e3}
.ok{color:#56d364}.bad{color:#ff7b72}.warn{color:#e3b341}
pre{margin:0;white-space:pre-wrap;word-break:break-word;font-size:12px;color:#c9d4e3;max-height:320px;overflow:auto}
.log{font-size:11px;line-height:1.45;color:#9fb0c3}
</style></head><body>
<header><h1>立法院直播監聽狀態</h1>
<span id="proc" class="badge down">載入中</span>
<span id="meeting" class="muted"></span><span id="updated" class="muted mono" style="margin-left:auto"></span></header>
<main>
<div class="grid">
 <div class="kpi"><div class="label">ASR 語音段</div><div class="value mono" id="k-seg">—</div></div>
 <div class="kpi"><div class="label">通知資訊卡（提醒）</div><div class="value mono" id="k-card">—</div></div>
 <div class="kpi"><div class="label">Google Chat 送出</div><div class="value mono ok" id="k-gc">—</div></div>
 <div class="kpi"><div class="label">LINE 送出</div><div class="value mono ok" id="k-line">—</div></div>
 <div class="kpi"><div class="label">LINE 本月用量</div><div class="value mono" id="k-quota">—</div></div>
 <div class="kpi"><div class="label">目前階段</div><div class="value" id="k-stage" style="font-size:18px">—</div></div>
</div>
<section><h2>監聽畫面（即時同步） <span class="muted" id="frame-meta"></span></h2>
 <div class="body" style="display:grid;grid-template-columns:1.25fr 1fr;gap:14px">
  <div>
   <div style="position:relative;width:100%;aspect-ratio:16/9;background:#000;border-radius:8px;overflow:hidden">
    <img id="frame-img" alt="監聽擷取畫面" style="width:100%;height:100%;object-fit:contain;display:block">
    <div id="roi-layer" style="position:absolute;inset:0;pointer-events:none"></div>
   </div>
   <div class="muted" style="font-size:11px;margin-top:5px">↑ 監聽程式目前擷取的影格（每 3 秒更新）與 OCR 裁切框：
    <span style="color:#56d364">左＝委員／備詢者依模式</span>、<span style="color:#e3b341">右</span>、<span style="color:#58a6ff">牆鐘</span></div>
  </div>
  <div style="display:flex;flex-direction:column;gap:8px">
   <div id="yt-wrap" style="position:relative;width:100%;aspect-ratio:16/9;background:#000;border-radius:8px;overflow:hidden;display:flex;align-items:center;justify-content:center">
    <button id="yt-btn" style="padding:10px 16px;border-radius:8px;border:1px solid #58a6ff;background:#1f6feb;color:#fff;font-size:13px;cursor:pointer">▶ 載入直播畫面（含聲音）</button>
   </div>
   <div style="display:flex;gap:8px;flex-wrap:wrap">
    <button id="yt-reload" style="padding:6px 10px;border-radius:6px;border:1px solid #3a4656;background:#171c24;color:#e6edf3;cursor:pointer">↻ 重新載入至最新直播</button>
    <a id="yt-open" target="_blank" rel="noopener" style="padding:6px 10px;border-radius:6px;border:1px solid #3a4656;background:#171c24;color:#58a6ff;text-decoration:none">在 YouTube 開啟（含聲音）</a>
   </div>
   <div class="muted" style="font-size:11px">↑ 預設不自動載入 YouTube（避免分頁在背景被瀏覽器凍結/延遲如 08:28 測試畫面）；點按鈕後由使用者手勢載入可播放聲音，重新載入按鈕可跳回直播最新點。左側「監聽擷取影格」為監聽程式實際 OCR 的即時影格（每 3 秒）。</div>
  </div>
 </div></section>
<div class="cols">
 <div>
  <section><h2>議程案群進度 <span class="muted mono" id="groups-info"></span></h2>
   <div class="body"><div id="groups" style="display:flex;gap:8px;flex-wrap:wrap"></div>
   <div class="muted" style="font-size:11px;margin-top:6px">今日案群：工程會 1-38（已結束）→ 數位產業署 1-13｜14-28｜29-48｜主決議 49-56</div></div></section>
  <section id="fsm-sec" style="border-color:#2ea043"><h2 style="color:#56d364">✅ 定案資訊卡（主席裁示後產生，待您確認送出） <span class="muted mono" id="fsm-count"></span></h2>
   <div class="body" id="fsm-cards"><span class="muted">尚未有定案卡（等待主席裁示）</span></div></section>
  <section id="pending-sec" style="border-color:#d29922"><h2 style="color:#e3b341">舊引擎草稿（已停用，僅備查） <span class="muted mono" id="pending-count"></span></h2>
   <div class="body" id="pending-cards"><span class="muted">無</span></div></section>
  <section><h2>通知資訊卡做成狀況 <span class="muted mono" id="card-updated"></span></h2>
   <div class="body" id="cards"><span class="muted">尚無通知資訊卡</span></div></section>
  <section><h2>最新逐字稿 <span class="muted" id="seg-count"></span></h2>
   <div class="body"><pre id="segments">—</pre></div></section>
 </div>
 <div>
  <section><h2>監聽來源與程序</h2><div class="body"><pre id="source">—</pre></div></section>
  <section><h2>LOG 尾端</h2><div class="body"><pre class="log" id="log">—</pre></div></section>
  <section><h2>心跳（院會模式）</h2><div class="body"><pre class="log" id="hb">—</pre></div></section>
 </div>
</div>
</main>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function badge(st){if(st==='sent'||st==='dry_run')return '<span class="ok">✓ '+esc(st)+'</span>';
 if(st==='—')return '<span class="muted">— 尚未送</span>';
 return '<span class="bad">✗ '+esc(st)+'</span>';}
let __busy=false, __fails=0, __imgLoading=false;
async function tick(){
 if(__busy) return; __busy=true;
 try{const ac=new AbortController(); const tm=setTimeout(()=>ac.abort(),4000);
  const r=await fetch('/api/status',{cache:'no-store',signal:ac.signal}); clearTimeout(tm); if(!r.ok) throw new Error('http '+r.status);
  const d=await r.json(); __fails=0;
  $('proc').textContent=d.running?`監聽中 PID ${d.pids.join(', ')}`:'已停止';
  $('proc').className='badge '+(d.running?'live':'down');
  $('meeting').textContent=d.meeting||''; $('updated').textContent='更新 '+d.updated;
  $('k-seg').textContent=d.counts.segments; $('k-card').textContent=d.counts.alerts;
  const sc=d.status_counts||{};
  $('k-gc').textContent=(sc['gchat:sent']||0)+(sc['gchat:failed']?`（失敗 ${sc['gchat:failed']}）`:'');
  $('k-line').textContent=(sc['line:sent']||0)+(sc['line:failed']?`（失敗 ${sc['line:failed']}）`:'');
  $('k-quota').textContent=d.line_quota?`${d.line_quota.count}`:'—';
  $('k-stage').textContent=d.stage||'（委員會模式）';
  const GROUPS=[{k:'1-13',n:'數產 1-13'},{k:'14-28',n:'數產 14-28'},{k:'29-48',n:'數產 29-48'},{k:'49-56',n:'主決議 49-56'}];
  const done=new Set((d.groups_done||[]).map(x=>x.replace(/第|案/g,'')));
  $('groups').innerHTML=GROUPS.map(g=>{const on=done.has(g.k);
    return `<span style="padding:6px 12px;border-radius:8px;font-size:12px;border:1px solid ${on?'#2ea043':'#3a4656'};background:${on?'rgba(46,160,67,.15)':'#171c24'};color:${on?'#56d364':'#8b98a8'}">${on?'✓ ':''}${g.n}</span>`;}).join('');
  $('groups-info').textContent=done.size?`${done.size}/4 群組已定案`:'等待主席裁示';
  const fsm=d.fsm_cards||[];
  $('fsm-count').textContent=fsm.length?`${fsm.length} 張待確認`:'';
  $('fsm-cards').innerHTML=fsm.length?fsm.map(c=>`<div class="card" style="border-color:#2ea043">
     <div class="head"><b>${esc(c.case_no||'')}</b><span class="tag">${esc(c.agency||'')}</span><span class="tag">${esc(c.result||'')}</span><span class="muted mono">${esc(c.created_at||'')}</span></div>
     <pre style="white-space:pre-wrap">${esc(c.text||'')}</pre>
     ${((c.missing||[]).length)?`<div style="color:#e3b341;font-size:12px">缺件：${esc((c.missing||[]).join('、'))}（仍可送出，卡上已標註）</div>`:''}
     <div style="margin-top:8px;display:flex;gap:8px">
      <button onclick="decide('${esc(c.id)}','approve')" style="padding:6px 12px;border-radius:6px;border:0;background:#2ea043;color:#fff;cursor:pointer">✓ 確認送出 Google Chat</button>
      <button onclick="decide('${esc(c.id)}','reject')" style="padding:6px 12px;border-radius:6px;border:1px solid #3a4656;background:#171c24;color:#e6edf3;cursor:pointer">✗ 不送出</button>
     </div></div>`).join(''):'<span class="muted">尚未有定案卡（等待主席裁示）</span>';
  const pend=(d.pending_cards||[]).filter(x=>x.kind!=='fsm_ruling_card');
  $('pending-count').textContent=pend.length?`${pend.length} 張待確認`:'';
  $('pending-cards').innerHTML=pend.length?pend.map(c=>`<div class="card" style="border-color:#d29922">
     <div class="head"><b>${esc(c.member||'')}</b><span class="tag">${esc(c.agency||'')}</span><span class="tag">${esc(c.case_no||'')}</span><span class="tag">${esc(c.result||'')}</span><span class="muted mono">${esc(c.created_at||'')}</span></div>
     <pre style="white-space:pre-wrap">${esc(c.text||'')}</pre>
     <div style="margin-top:8px;display:flex;gap:8px">
      <button onclick="decide('${esc(c.id)}','approve')" style="padding:6px 12px;border-radius:6px;border:0;background:#2ea043;color:#fff;cursor:pointer">✓ 確認送出 Google Chat</button>
      <button onclick="decide('${esc(c.id)}','reject')" style="padding:6px 12px;border-radius:6px;border:1px solid #3a4656;background:#171c24;color:#e6edf3;cursor:pointer">✗ 不送出</button>
     </div></div>`).join(''):'<span class="muted">目前無待確認卡片（數位產業署案成立後，草案會先出現在此）</span>';
  $('card-updated').textContent=d.alerts.length?`共 ${d.counts.alerts} 張`:'等待命中';
  $('cards').innerHTML=d.alerts.length?d.alerts.map(a=>`<div class="card">
    <div class="head"><b>${esc(a.member||'（未辨識）')}</b><span class="tag">${esc(a.time)}</span>
    <span class="tag">${esc((a.keywords||[]).join('、'))}</span>
    <span class="tag">GChat ${badge(a.gchat_status)}</span><span class="tag">LINE ${badge(a.line_status)}</span></div>
    <div class="mono" style="font-size:11px;color:#8b98a8">ID #${a.id}｜要求：${esc(a.request||'—')}｜期限：${esc(a.deadline||'—')}</div>
    ${a.summary?`<div style="margin-top:4px">${esc(a.summary)}</div>`:''}
    <pre style="margin-top:6px">${esc(a.text||'')}</pre></div>`).join(''):'<span class="muted">尚無通知資訊卡（等待關鍵詞命中）</span>';
  $('seg-count').textContent=`共 ${d.counts.segments} 段`;
  $('segments').textContent=(d.segments||[]).map(s=>`[${esc(s.member||'未辨識')}] ${esc(s.text||'')}`).join('\\n')||'—';
  $('source').textContent=(d.sessions||[]).map(s=>`session #${s.id} ${s.started_at}\\n${s.source}`).join('\\n\\n')||'—';
  $('log').textContent=(d.log_tail||[]).join('\\n').slice(-3000)||'—';
  // 監聽畫面同步：監聽擷取影格為主；YouTube 直播由按鈕載入（可含聲音、可重載至最新）
  window.__ytId=d.youtube_id||'';
  function loadLive(withSound){
    const id=window.__ytId; if(!id) return;
    const yt=$('yt-wrap');
    const src=`https://www.youtube.com/embed/${id}?autoplay=1&playsinline=1&rel=0${withSound?'':'&mute=1'}&cb=${Date.now()}`;
    yt.innerHTML=`<iframe style="position:absolute;inset:0;width:100%;height:100%;border:0"
      src="${src}" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe>`;
  }
  if(d.youtube_id){
    $('yt-open').href=`https://www.youtube.com/watch?v=${d.youtube_id}`;
    $('yt-btn').onclick=()=>loadLive(true);
    $('yt-reload').onclick=()=>loadLive(true);
  }
  if(d.layout==='plenary'){
    $('roi-layer').innerHTML=`<div style="position:absolute;left:3%;top:18%;width:11.5%;height:60%;border:2px solid #56d364;box-shadow:0 0 0 1px #0008"></div>
    <div style="position:absolute;left:89.5%;top:20%;width:6%;height:30%;border:2px solid #e3b341;box-shadow:0 0 0 1px #0008"></div>
    <div style="position:absolute;left:42%;top:90%;width:43%;height:10%;border:2px solid #58a6ff"></div>`;
  }else{
    $('roi-layer').innerHTML=`<div style="position:absolute;left:3%;top:18%;width:11.5%;height:60%;border:2px solid #56d364;box-shadow:0 0 0 1px #0008"></div>
    <div style="position:absolute;left:87.5%;top:21%;width:11%;height:59%;border:2px solid #e3b341;box-shadow:0 0 0 1px #0008"></div>
    <div style="position:absolute;left:42%;top:90%;width:43%;height:10%;border:2px solid #58a6ff"></div>`;
  }
  if(d.frame_available && !__imgLoading){
    const img=$('frame-img');
    const pre=new Image(); __imgLoading=true;
    pre.onload=()=>{img.src=pre.src; __imgLoading=false;
      $('frame-meta').textContent='影格 '+new Date().toLocaleTimeString();};
    pre.onerror=()=>{__imgLoading=false;
      $('frame-meta').textContent='監聽影格重試中…';};
    pre.src='/api/frame?ts='+Date.now();
  }
  $('hb').textContent=(d.heartbeat_tail||[]).join('\\n')||'（無心跳資料）';
 }catch(e){__fails++; if(__fails>=2){$('proc').textContent='UI 狀態重試中…';$('proc').className='badge down';}}
 finally{__busy=false;}
}
async function decide(id,action){
 if(action==='approve' && !confirm('確認送出這張資訊卡到 Google Chat？')) return;
 try{await fetch('/api/approve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,action})});}catch(e){}
 tick();
}
window.decide=decide;
tick();setInterval(tick,3000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    args = None

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        if self.path.startswith("/api/approve"):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                pid = body.get("id", "")
                action = body.get("action", "approve")
            except Exception as exc:
                self._json(400, {"ok": False, "error": repr(exc)})
                return
            items = load_pending(self.args)
            item = next((x for x in items if x.get("id") == pid), None)
            if item is None:
                self._json(404, {"ok": False, "error": "not found"})
                return
            if action == "reject":
                item["status"] = "rejected"
                item["decided_at"] = time.strftime("%H:%M:%S")
                save_pending(self.args, items)
                self._json(200, {"ok": True, "status": "rejected"})
                return
            try:
                from monitor.gchat import GChatClient, load_webhook_url
                gc = GChatClient(load_webhook_url())
                ok = gc.send(item.get("text", ""))
            except Exception as exc:
                ok = False
                gc = None
            item["status"] = "sent" if ok else "failed"
            item["sent_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            if not ok and gc is not None:
                item["error"] = gc.last_error
            save_pending(self.args, items)
            if ok:
                try:
                    from monitor.storage import Store
                    store = Store(self.args.db)
                    sid = store.conn.execute(
                        "SELECT MAX(id) FROM sessions").fetchone()[0]
                    aid = store.add_alert(
                        sid, None, "budget", 0,
                        [item.get("agency", ""), item.get("result", "")],
                        [], item.get("text", ""), None,
                        source="budget:confirmed",
                        member=item.get("member"),
                        request=item.get("result"),
                        summary=f"人工確認送出 {item.get('id')}")
                    store.add_gchat_push(alert_id=aid, status="sent",
                                         error=None)
                    store.close()
                except Exception:
                    pass
            self._json(200, {"ok": ok, "status": item["status"]})
            return
        self._json(404, {"ok": False, "error": "unknown"})

    def _json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/frame"):
            frame, err = capture_frame(self.args)
            if frame is None:
                body = json.dumps({"error": err}, ensure_ascii=False).encode()
                self.send_response(502)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
                return
            body = frame.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/api/status"):
            body = json.dumps(collect_status(self.args), ensure_ascii=False,
                              default=str).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--heartbeat", default=None)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--meeting", default="")
    ap.add_argument("--youtube-id", default="",
                    help="直播 YouTube video id（UI 內嵌原始直播畫面）")
    ap.add_argument("--frame-source", default="",
                    help="監聽擷取影格來源（HLS URL 或 /tmp/xxx.txt 路徑）")
    ap.add_argument("--layout", choices=["committee", "plenary"],
                    default="committee", help="裁切框顯示模式")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args()
    Handler.args = args
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"狀態 UI: http://{args.host}:{args.port}（Ctrl-C 停止）")
    srv.serve_forever()


if __name__ == "__main__":
    main()
