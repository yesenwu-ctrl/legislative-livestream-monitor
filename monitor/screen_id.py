"""畫面辨識委員（v9）：讀立法院議場「發言登記表」紅底高亮列。

原理（2026-12-15 在 11/09 VOD 影格驗證）：
- 議場左側螢幕顯示發言登記順序，目前發言者以紅底高亮（如「9.邱若華」）。
- 底部 banner 顯示「委員會｜案名」與會議時鐘。
- 作法：ffmpeg 抽影格 → numpy 找紅底區塊 → 裁切放大 → tesseract（chi_tra）
  OCR → 名冊校正（NameRoster）→ 委員姓名。
- 用途：直播或 VOD 的「委員來源」優先序：畫面辨識 → 語音唱名 → 未辨識。
- 無畫面（純音訊）或畫面樣式不同時會失敗，回 None 由呼叫端 fallback。
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from .extract import NameRoster


def _ffmpeg() -> str:
    return shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def grab_frame(video: str, seconds: float, out_jpg: Path) -> bool:
    """從影片（或直播 URL）抓 t=seconds 的一張影格。"""
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [_ffmpeg(), "-v", "error", "-ss", f"{seconds:.2f}", "-i", video,
         "-frames:v", "1", "-q:v", "3", str(out_jpg), "-y"],
        capture_output=True, timeout=120)
    return out_jpg.exists() and out_jpg.stat().st_size > 2000


def _ocr(img_path: Path, lang: str = "chi_tra", psm: int = 7) -> str:
    tesseract = shutil.which("tesseract") or "/opt/homebrew/bin/tesseract"
    # cwd 設在圖片資料夾、傳相對檔名：某些工作目錄下 tesseract 讀絕對路徑會失敗
    proc = subprocess.run(
        [tesseract, Path(img_path).name, "-", "-l", lang, "--psm", str(psm)],
        capture_output=True, text=True, errors="replace", timeout=60,
        cwd=str(Path(img_path).parent))
    return (proc.stdout or "").strip()


def _red_boxes(frame: Image.Image) -> list[tuple[int, int, int, int]]:
    """找出畫面左上發言登記表的紅底區塊 bbox。"""
    arr = np.array(frame.convert("RGB"))
    h, w = arr.shape[:2]
    region = arr[: int(h * 0.72), : int(w * 0.58)]
    red = ((region[:, :, 0] > 140) & (region[:, :, 1] < 95)
           & (region[:, :, 2] < 95))
    if red.sum() < 150:
        return []
    ys, xs = np.where(red)
    return [(int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))]


def read_speaker(frame_path: Path, roster: NameRoster | None = None) -> str:
    """回傳畫面高亮列的委員姓名；讀不到回空字串。"""
    try:
        frame = Image.open(frame_path)
    except OSError:
        return ""
    boxes = _red_boxes(frame)
    if not boxes:
        return ""
    x0, y0, x1, y1 = boxes[0]
    # 實測：不加 padding、放大 3 倍 OCR 最穩（加 padding 反而變空白）
    text = ""
    with tempfile.TemporaryDirectory() as tmp:
        for pad, scale in ((0, 3), (0, 2), (2, 3)):
            crop = frame.crop((max(0, x0 - pad), max(0, y0 - pad),
                               x1 + pad, y1 + pad))
            crop = crop.resize((crop.width * scale, crop.height * scale))
            p = Path(tmp) / f"crop_{pad}_{scale}.png"
            crop.save(p)
            text = _ocr(p, "chi_tra", psm=7)
            if text:
                break
    m = re.search(r"[0-9０-９]+\s*[.、．]?\s*([\u4e00-\u9fff]{2,4})", text)
    if not m:
        m = re.search(r"([\u4e00-\u9fff]{2,4})", text)
    if not m:
        return ""
    name = m.group(1)
    if roster is not None:
        fixed = roster.correct(name)
        return fixed or ""
    return name


def read_banner(frame_path: Path) -> str:
    """OCR 底部 banner（委員會／案名），失敗回空字串。"""
    try:
        frame = Image.open(frame_path).convert("L")
    except OSError:
        return ""
    w, h = frame.size
    crop = frame.crop((int(w * 0.08), int(h * 0.70),
                       int(w * 0.95), int(h * 0.90)))
    crop = crop.resize((crop.width * 2, crop.height * 2))
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "banner.png"
        crop.save(p)
        return _ocr(p, "chi_tra", psm=6).replace("\n", " ").strip()


def identify_at(video: str, seconds: float,
                roster: NameRoster | None = None) -> tuple[str, str]:
    """抽該時間點影格並辨識 → (委員, banner 文字)。"""
    with tempfile.TemporaryDirectory() as tmp:
        frame = Path(tmp) / "frame.jpg"
        if not grab_frame(video, seconds, frame):
            return "", ""
        return read_speaker(frame, roster), read_banner(frame)


def backfill_unidentified(db: str, session_id: int, video: str,
                          legislators: str | None = None,
                          step: float = 20.0) -> dict:
    """把「委員（未辨識）」區塊用畫面辨識補上委員。

    對每個未辨識連續區塊，每 step 秒抽一張影格辨識，取多數決；成功者
    寫回 segments.member 與對應 alerts.member。
    """
    from .storage import Store
    store = Store(db)
    roster = (NameRoster.load(legislators, "交通委員會")
              if legislators and Path(legislators).exists() else None)
    rows = store.conn.execute(
        "SELECT id, start_sec, text FROM segments WHERE session_id = ?"
        " ORDER BY start_sec", (session_id,)).fetchall()
    unk = [r for r in rows if r[2] == "委員（未辨識）"]
    blocks: list[list[tuple]] = []
    for r in unk:
        if blocks and r[1] - blocks[-1][-1][1] < 45:
            blocks[-1].append(r)
        else:
            blocks.append([r])
    fixed_blocks = 0
    for block in blocks:
        votes: dict[str, int] = {}
        t = block[0][1] + 5.0
        while t <= block[-1][1] + 1:
            name, _banner = identify_at(video, t, roster)
            if name:
                votes[name] = votes.get(name, 0) + 1
            t += step
        if not votes:
            continue
        best = max(votes, key=votes.get)
        if votes[best] < max(1, len(votes) and 1):
            continue
        for _id, start, _text in block:
            store.conn.execute("UPDATE segments SET member = ? WHERE id = ?",
                               (best, _id))
        lo, hi = block[0][1], block[-1][1]
        store.conn.execute(
            "UPDATE alerts SET member = ? WHERE session_id = ?"
            " AND start_sec BETWEEN ? AND ?", (best, session_id, lo, hi))
        fixed_blocks += 1
    store.conn.commit()
    store.close()
    return {"blocks": len(blocks), "fixed": fixed_blocks}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="monitor.screen_id",
        description="從影片畫面（發言登記表紅底）辨識目前發言委員")
    parser.add_argument("--video", required=True, help="影片檔或直播 URL")
    parser.add_argument("--at", type=float, default=None, help="單一時間點秒數")
    parser.add_argument("--db", default=None, help="要回填的 SQLite")
    parser.add_argument("--session", type=int, default=1)
    parser.add_argument("--legislators", default=None)
    parser.add_argument("--step", type=float, default=20.0)
    args = parser.parse_args(argv)
    if args.db:
        result = backfill_unidentified(args.db, args.session, args.video,
                                       args.legislators, args.step)
        print(f"未辨識區塊 {result['blocks']} 個 → 補上 {result['fixed']} 個")
        return 0
    if args.at is None:
        parser.error("需要 --at 或 --db")
    roster = (NameRoster.load(args.legislators, "交通委員會")
              if args.legislators else None)
    name, banner = identify_at(args.video, args.at, roster)
    print(f"委員：{name or '（讀不到）'}　banner：{banner[:80]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
