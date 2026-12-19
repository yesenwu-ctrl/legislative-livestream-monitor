#!/usr/bin/env python3
"""015 bridge repair acceptance tests (isolated fake-task harness).

Each criterion runs against a fresh temporary bare git remote + control clone.
A fake pi binary is used (no LLM tokens) that emits pi-compatible JSON events,
writes outbox files, and can simulate failure / main merge / model processes.
Evidence with millisecond timestamps is written next to this script.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

TZ = timezone(timedelta(hours=8))
OUT = Path(__file__).resolve().parent
EVID = OUT / "evidence"


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="milliseconds")


def now_ms() -> float:
    return time.time() * 1000.0


def git(args, cwd=None, check=True):
    p = subprocess.run(["git"] + list(args), cwd=str(cwd) if cwd else None,
                       capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {args} failed rc={p.returncode}: {p.stderr[:500]}")
    return p


def pid_alive(pid: int) -> bool:
    p = subprocess.run(["ps", "-p", str(pid), "-o", "stat="],
                       capture_output=True, text=True)
    stat = p.stdout.strip()
    return bool(stat) and not stat.startswith("Z")


# Load the real repaired bridge.py.
spec = importlib.util.spec_from_file_location(
    "bridge_under_test", str(Path.home() / "agent-bridge" / "bridge.py"))
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

# Shared fake binaries for all sandboxes.
TOOLS = Path(tempfile.mkdtemp(prefix="bridge-acc-tools-"))
BIN_DIR = TOOLS / "bin"
BIN_DIR.mkdir(parents=True)
FAKE_PI = TOOLS / "fake-pi"
FAKE_PI.write_text(r'''#!/usr/bin/python3
import json, os, re, subprocess, sys, time
from pathlib import Path

if "--version" in sys.argv:
    print("fake-pi 9.9.9")
    sys.exit(0)
prompt = ""
if "-p" in sys.argv:
    prompt = sys.argv[sys.argv.index("-p") + 1]
task = Path.cwd().name
logp = os.environ.get("FAKE_PI_LOG")
if logp:
    with open(logp, "a", encoding="utf-8") as fh:
        fh.write(f"{time.time()*1000:.3f}\t{task}\n")

if "FAKE_SPAWN_LLAMA=1" in prompt:
    pidfile = os.environ["FAKE_CHILD_PID_FILE"]
    pids = []
    for cmd in ([str(Path(os.environ["FAKE_BIN_DIR"]) / "llama-server"), "--port", "18080"],
                [str(Path(os.environ["FAKE_BIN_DIR"]) / "ollama"), "runner", "--model", "fake"]):
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        pids.append(p.pid)
    Path(pidfile).write_text("\n".join(str(x) for x in pids), encoding="utf-8")

if "FAKE_CHANGE_MAIN=1" in prompt:
    subprocess.run(["git", "-c", "user.name=Fake Pi",
                    "-c", "user.email=fake@localhost",
                    "commit", "--allow-empty", "-q", "-m", "fake merge to main"],
                   cwd=str(Path.cwd()), check=True)
    subprocess.run(["git", "push", "-q", "origin", "HEAD:main"],
                   cwd=str(Path.cwd()), check=True)

m = re.search(r"FAKE_TURNS=(\d+)", prompt)
turns = int(m.group(1)) if m else 2
for _ in range(turns):
    print(json.dumps({"type": "turn_end", "message": {"role": "assistant",
                     "usage": {"cost": {"total": 0.001}}}}), flush=True)

if "FAKE_FAIL=1" in prompt:
    sys.stderr.write("fake pi failure\n")
    sys.stderr.flush()
    sys.exit(3)

out = Path.cwd() / "handoff" / "outbox" / task
out.mkdir(parents=True, exist_ok=True)
(out / "result.txt").write_text(
    f"task={task}\nfinished_ms={time.time()*1000:.3f}\n", encoding="utf-8")
sys.exit(0)
''', encoding="utf-8")
FAKE_PI.chmod(0o755)
for name in ("llama-server", "ollama"):
    p = BIN_DIR / name
    p.write_text("#!/bin/sh\nsleep 300\n", encoding="utf-8")
    p.chmod(0o755)


def patch_bridge(root: Path):
    base = root / "base"
    bridge.BASE = base
    bridge.CONTROL = base / "control"
    bridge.WORKTREES = base / "worktrees"
    bridge.LOGDIR = base / "logs"
    bridge.LOCK = base / "run.lock"
    bridge.STATE_FILE = base / "state.json"
    bridge.BRIDGE_LOG = base / "bridge.log"
    bridge.REPO_URL = str(root / "remote.git")
    bridge.PI_BIN = str(FAKE_PI)
    return base


def make_sandbox(name: str):
    root = Path(tempfile.mkdtemp(prefix=f"bridge-acc-{name}-"))
    remote = root / "remote.git"
    git(["init", "--bare", "-q", str(remote)])
    git(["-C", str(remote), "symbolic-ref", "HEAD", "refs/heads/main"])
    seed = root / "seed"
    seed.mkdir()
    git(["init", "-q", "-b", "main"], cwd=seed)
    (seed / "README.md").write_text("seed\n", encoding="utf-8")
    git(["add", "."], cwd=seed)
    git(["-c", "user.name=Seed", "-c", "user.email=seed@localhost",
         "commit", "-q", "-m", "seed main"], cwd=seed)
    git(["checkout", "-q", "-b", "handoff"], cwd=seed)
    for d in ("handoff/inbox", "handoff/archive", "handoff/outbox", "handoff/logs"):
        (seed / d).mkdir(parents=True, exist_ok=True)
        (seed / d / ".gitkeep").write_text("", encoding="utf-8")
    (seed / "handoff" / "STATUS.md").write_text(
        "# Muse ↔ Pi 交接 STATUS\n\n- 狀態: 待執行\n- 任務名: —\n", encoding="utf-8")
    (seed / "handoff" / "README.md").write_text("# test handoff\n", encoding="utf-8")
    git(["add", "."], cwd=seed)
    git(["-c", "user.name=Seed", "-c", "user.email=seed@localhost",
         "commit", "-q", "-m", "seed handoff"], cwd=seed)
    git(["remote", "add", "origin", str(remote)], cwd=seed)
    git(["push", "-q", "origin", "main", "handoff"], cwd=seed)
    muse = root / "muse"
    git(["clone", "-q", str(remote), str(muse)])
    git(["checkout", "-q", "handoff"], cwd=muse)
    base = patch_bridge(root)
    os.environ["FAKE_PI_LOG"] = str(root / "invocations.log")
    os.environ["FAKE_CHILD_PID_FILE"] = str(root / "child_pids.txt")
    os.environ["FAKE_BIN_DIR"] = str(BIN_DIR)
    return {"root": root, "remote": remote, "seed": seed, "muse": muse, "base": base}


def enqueue(env, files: dict):
    muse = env["muse"]
    for name, text in files.items():
        p = muse / "handoff" / "inbox" / f"{name}.md"
        p.write_text(text, encoding="utf-8")
    git(["add", "handoff/inbox"], cwd=muse)
    git(["-c", "user.name=Muse", "-c", "user.email=muse@localhost",
         "commit", "-q", "-m", "enqueue fake tasks"], cwd=muse)
    git(["push", "-q", "origin", "handoff"], cwd=muse)


def parse_status(path: Path) -> dict:
    fields = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("- ") and ":" in line:
            k, v = line[2:].split(":", 1)
            fields[k.strip()] = v.strip()
    return fields


def read_meta(base: Path, task_prefix: str) -> dict:
    logs = base / "control" / "handoff" / "logs"
    candidates = sorted(logs.glob(f"{task_prefix}*.meta.json"), key=lambda p: p.stat().st_mtime)
    if not candidates:
        return {}
    return json.loads(candidates[-1].read_text(encoding="utf-8"))


def invocations(env):
    p = env["root"] / "invocations.log"
    if not p.exists():
        return []
    return [line.split("\t", 1) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def capture_env_log(env, eid):
    EVID.mkdir(exist_ok=True)
    src = env["base"] / "bridge.log"
    if src.exists():
        shutil.copy2(src, EVID / f"{eid}-bridge.log")
    status = env["base"] / "control" / "handoff" / "STATUS.md"
    if status.exists():
        shutil.copy2(status, EVID / f"{eid}-STATUS.md")


def run_test(eid, title, fn):
    started = now_iso()
    t0 = now_ms()
    try:
        checks, details, env = fn()
        passed = all(checks.values())
        error = ""
    except Exception as exc:
        checks, details, env, passed = {}, {}, None, False
        error = f"{type(exc).__name__}: {exc}"
    ended = now_iso()
    dur = round(now_ms() - t0, 3)
    if env:
        capture_env_log(env, eid)
    log_lines = []
    if env and (env["base"] / "bridge.log").exists():
        log_lines = (env["base"] / "bridge.log").read_text(encoding="utf-8").splitlines()
    result = {
        "id": eid, "title": title, "passed": passed,
        "started_at": started, "ended_at": ended, "duration_ms": dur,
        "checks": checks, "details": details, "error": error,
        "bridge_log": log_lines,
    }
    print(f"[{ended}] {eid} {'PASS' if passed else 'FAIL'} ({dur} ms)")
    for k, v in checks.items():
        print(f"  - {k}: {'OK' if v else 'FAIL'}")
    if error:
        print(f"  ERROR: {error}")
    return result


# --------------------------------------------------------------------------
# 1. approved merge / unauthorized main change
# --------------------------------------------------------------------------
def test_approved_merge():
    env = make_sandbox("approved-merge")
    enqueue(env, {"010-approved-merge": (
        "# 010 approved merge\n"
        "上限：max_turns=80、max_cost US$2、timeout 3600s。\n"
        "邊界：使用者已核准合併進 main。\n"
        "FAKE_CHANGE_MAIN=1\nFAKE_TURNS=3\n")})
    before = git(["-C", str(env["base"]), "rev-parse", "origin/main"], check=False).stdout.strip()
    rc = bridge.main()
    status = parse_status(env["base"] / "control" / "handoff" / "STATUS.md")
    meta = read_meta(env["base"], "010-approved-merge")
    after = meta.get("main_sha_after", "")
    checks = {
        "main_rc_0": rc == 0,
        "status_pending_review_not_failed": status.get("狀態") == "待評分",
        "failure_reason_dash": status.get("失敗原因") == "—",
        "meta_merge_approved_true": meta.get("merge_approved") is True,
        "meta_main_changed_true": meta.get("main_changed") is True,
        "main_sha_actually_changed": bool(meta.get("main_sha_before")) and
                                     meta.get("main_sha_before") != after,
        "prompt_archived": (env["base"] / "control" / "handoff" / "archive" /
                            "010-approved-merge.md").exists(),
        "inbox_empty": not (env["base"] / "control" / "handoff" / "inbox" /
                            "010-approved-merge.md").exists(),
    }
    details = {"status": status, "meta_main_before": meta.get("main_sha_before"),
               "meta_main_after": after, "meta_merge_approved": meta.get("merge_approved"),
               "meta_main_changed": meta.get("main_changed")}
    return checks, details, env


def test_unauthorized_main():
    env = make_sandbox("unauthorized-main")
    enqueue(env, {"011-unauthorized-main": (
        "# 011 unauthorized main change\n"
        "上限：max_turns=80、max_cost US$2、timeout 3600s。\n"
        "未經使用者核准合併 main；不得改 main。\n"
        "FAKE_CHANGE_MAIN=1\nFAKE_TURNS=2\n")})
    rc = bridge.main()
    status = parse_status(env["base"] / "control" / "handoff" / "STATUS.md")
    meta = read_meta(env["base"], "011-unauthorized-main")
    reason = status.get("失敗原因", "")
    checks = {
        "main_rc_0": rc == 0,
        "status_failed": status.get("狀態") == "失敗",
        "reason_boundary_violation": "boundary violation" in reason and "origin/main" in reason,
        "meta_reason_nonempty": "boundary violation" in meta.get("reason", ""),
        "prompt_archived": (env["base"] / "control" / "handoff" / "archive" /
                            "011-unauthorized-main.md").exists(),
        "inbox_empty": not (env["base"] / "control" / "handoff" / "inbox" /
                            "011-unauthorized-main.md").exists(),
    }
    details = {"status": status, "meta_reason": meta.get("reason"),
               "meta_main_sha_before": meta.get("main_sha_before"),
               "meta_main_sha_after": meta.get("main_sha_after")}
    return checks, details, env


# --------------------------------------------------------------------------
# 2. failed task auto-archived, no rerun / no auto-retry
# --------------------------------------------------------------------------
def test_failure_archive_no_rerun():
    env = make_sandbox("failure-archive")
    enqueue(env, {
        "010-fail-task": ("# 010 fail task\n上限：max_turns=80、max_cost US$2、timeout 3600s。\n"
                          "FAKE_FAIL=1\nFAKE_TURNS=1\n"),
        "011-next-task": ("# 011 next task\n上限：max_turns=80、max_cost US$2、timeout 3600s。\n"
                          "FAKE_TURNS=2\n"),
    })
    rc1 = bridge.main()
    status1 = parse_status(env["base"] / "control" / "handoff" / "STATUS.md")
    meta1 = read_meta(env["base"], "010-fail-task")
    inv1 = invocations(env)
    archived_fail = (env["base"] / "control" / "handoff" / "archive" /
                     "010-fail-task.md").exists()
    inbox_fail = (env["base"] / "control" / "handoff" / "inbox" /
                  "010-fail-task.md").exists()
    attempt2_files = list((env["base"] / "logs").glob("*attempt2*"))
    rc2 = bridge.main()
    status2 = parse_status(env["base"] / "control" / "handoff" / "STATUS.md")
    inv2 = invocations(env)
    rc3 = bridge.main()
    inv3 = invocations(env)
    fail_count = sum(1 for _, t in inv3 if t == "010-fail-task")
    next_count = sum(1 for _, t in inv3 if t == "011-next-task")
    checks = {
        "first_run_failed": rc1 == 0 and status1.get("狀態") == "失敗",
        "failure_reason_nonempty": "Pi 非零退出" in status1.get("失敗原因", "") and
                                   "Pi 非零退出" in meta1.get("reason", ""),
        "failed_prompt_archived": archived_fail and not inbox_fail,
        "no_auto_retry_single_attempt": len(inv1) == 1 and not attempt2_files,
        "failed_task_never_rerun_count_1": fail_count == 1,
        "next_queued_task_ran_once": rc2 == 0 and next_count == 1 and
                                     status2.get("任務名") == "011-next-task",
        "third_tick_no_more_runs": rc3 == 0 and len(inv3) == len(inv2),
    }
    details = {"status_after_fail": status1, "meta_fail_reason": meta1.get("reason"),
               "status_after_next": status2,
               "invocations": [{"ms": ms, "task": t} for ms, t in inv3]}
    return checks, details, env


# --------------------------------------------------------------------------
# 3. queue order by filename prefix, no jumping
# --------------------------------------------------------------------------
def test_queue_order():
    env = make_sandbox("queue-order")
    # Insert out of order in the same commit; bridge must run 001,002,003.
    enqueue(env, {
        "003-queue-c": "# 003\nFAKE_TURNS=1\n",
        "001-queue-a": "# 001\nFAKE_TURNS=1\n",
        "002-queue-b": "# 002\nFAKE_TURNS=1\n",
    })
    rcs = [bridge.main() for _ in range(4)]
    inv = invocations(env)
    order = [t for _, t in inv]
    status = parse_status(env["base"] / "control" / "handoff" / "STATUS.md")
    archived = [(env["base"] / "control" / "handoff" / "archive" / f"{n}.md").exists()
                for n in ("001-queue-a", "002-queue-b", "003-queue-c")]
    checks = {
        "order_is_prefix_sorted": order == ["001-queue-a", "002-queue-b", "003-queue-c"],
        "no_extra_execution_on_fourth_tick": len(order) == 3,
        "all_three_archived": all(archived),
        "final_status_pending_review_003": status.get("狀態") == "待評分" and
                                           status.get("任務名") == "003-queue-c",
        "monotonic_timestamps": all(float(inv[i][0]) < float(inv[i + 1][0])
                                    for i in range(len(inv) - 1)),
    }
    details = {"order": order, "rcs": rcs,
               "invocations": [{"ms": ms, "task": t} for ms, t in inv],
               "final_status": status}
    return checks, details, env


# --------------------------------------------------------------------------
# 4. task-launched model processes are closed automatically
# --------------------------------------------------------------------------
def test_process_cleanup():
    env = make_sandbox("process-cleanup")
    # Pre-existing model server: must NOT be killed by task cleanup.
    existing = subprocess.Popen([str(BIN_DIR / "llama-server"), "--port", "19999"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
    time.sleep(0.3)
    existing_before = pid_alive(existing.pid)
    enqueue(env, {"010-spawn-llama": (
        "# 010 spawn model servers\n"
        "上限：max_turns=80、max_cost US$2、timeout 3600s。\n"
        "FAKE_SPAWN_LLAMA=1\nFAKE_TURNS=2\n")})
    rc = bridge.main()
    status = parse_status(env["base"] / "control" / "handoff" / "STATUS.md")
    meta = read_meta(env["base"], "010-spawn-llama")
    pidfile = env["root"] / "child_pids.txt"
    pids = [int(x) for x in pidfile.read_text(encoding="utf-8").split()] if pidfile.exists() else []
    alive_after = [p for p in pids if pid_alive(p)]
    cleaned = meta.get("cleaned_processes", [])
    cleaned_pids = [int(s.split(":", 1)[0]) for s in cleaned if ":" in s]
    existing_after = pid_alive(existing.pid)
    checks = {
        "main_rc_0_status_done": rc == 0 and status.get("狀態") == "待評分",
        "two_children_spawned": len(pids) == 2,
        "all_task_children_dead": len(pids) == 2 and not alive_after,
        "meta_records_cleaned_pids": all(p in cleaned_pids for p in pids),
        "preexisting_llama_untouched": existing_before and existing_after,
    }
    details = {"child_pids": pids, "alive_after": alive_after,
               "cleaned_processes_meta": cleaned,
               "preexisting_pid": existing.pid, "preexisting_alive_after": existing_after}
    # Clean up the deliberately pre-existing test process.
    try:
        os.killpg(existing.pid, signal.SIGKILL)
    except Exception:
        try:
            existing.kill()
        except Exception:
            pass
    return checks, details, env


# --------------------------------------------------------------------------
# 5. missing / malformed limits fall back to default max_turns=80 and finish
# --------------------------------------------------------------------------
def test_default_max_turns():
    env = make_sandbox("default-limits")
    enqueue(env, {
        "010-no-limits": "# 010 no limits line\nFAKE_TURNS=80\n",
        "011-bad-limits": (
            "# 011 malformed limits\n"
            "上限：max_turns=abc、max_cost US$2、timeout 3600s。\n"
            "FAKE_TURNS=80\n"),
    })
    rc1 = bridge.main()
    meta1 = read_meta(env["base"], "010-no-limits")
    rc2 = bridge.main()
    meta2 = read_meta(env["base"], "011-bad-limits")
    status = parse_status(env["base"] / "control" / "handoff" / "STATUS.md")
    checks = {
        "no_limits_task_finished": rc1 == 0 and meta1.get("status") == "待評分" and
                                   meta1.get("turns") == 80 and
                                   meta1.get("returncode") == 0 and not meta1.get("reason"),
        "no_limits_default_max_turns_80": meta1.get("limits_effective", {}).get("max_turns") == 80,
        "bad_limits_task_finished": rc2 == 0 and meta2.get("status") == "待評分" and
                                    meta2.get("turns") == 80 and
                                    meta2.get("returncode") == 0 and not meta2.get("reason"),
        "bad_limits_default_max_turns_80": meta2.get("limits_effective", {}).get("max_turns") == 80,
        "final_status_pending_review_011": status.get("狀態") == "待評分" and
                                           status.get("任務名") == "011-bad-limits",
        "parse_limits_malformed_direct": bridge.parse_limits(
            "max_turns=0 max_cost=-1 timeout=oops") == {
                "max_turns": 80, "max_cost": 2.0, "timeout": 3600},
    }
    details = {
        "no_limits_limits_effective": meta1.get("limits_effective"),
        "no_limits_turns": meta1.get("turns"),
        "no_limits_duration_sec": meta1.get("duration_sec"),
        "bad_limits_limits_effective": meta2.get("limits_effective"),
        "bad_limits_turns": meta2.get("turns"),
        "bad_limits_duration_sec": meta2.get("duration_sec"),
        "final_status": status,
    }
    return checks, details, env


def main():
    tests = [
        ("1a_approved_merge", "核准的合併 main 不標失敗", test_approved_merge),
        ("1b_unauthorized_main", "未核准改 main 仍標違規", test_unauthorized_main),
        ("2_failure_archive_no_rerun", "失敗任務自動歸檔不重跑", test_failure_archive_no_rerun),
        ("3_queue_order", "佇列照檔名前綴序執行不插隊", test_queue_order),
        ("4_process_cleanup", "任務結束自動關閉拉起的模型程序", test_process_cleanup),
        ("5_default_max_turns_80", "上限沒寫/寫錯用預設 max_turns=80 跑完", test_default_max_turns),
    ]
    results = []
    for eid, title, fn in tests:
        results.append(run_test(eid, title, fn))
    summary = {
        "command": "python3 " + str(Path(__file__).resolve()),
        "bridge_py": str(Path.home() / "agent-bridge" / "bridge.py"),
        "started_at": now_iso(),
        "all_passed": all(r["passed"] for r in results),
        "results": results,
    }
    (OUT / "acceptance-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# 015 bridge 五條驗收實測紀錄（假任務、隔離沙盒）", "",
        f"- 執行指令：`{summary['command']}`",
        f"- 受測 bridge：`{summary['bridge_py']}`",
        f"- 完成時間：{now_iso()}",
        f"- 總結：{'全部通過' if summary['all_passed'] else '有項目失敗'}",
        "", "| 驗收 | 結果 | 開始（ms 時戳） | 結束（ms 時戳） | 耗時 ms |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(f"| {r['id']} {r['title']} | {'PASS' if r['passed'] else 'FAIL'} | "
                     f"{r['started_at']} | {r['ended_at']} | {r['duration_ms']} |")
    for r in results:
        lines += ["", f"## {r['id']} {r['title']} — {'PASS' if r['passed'] else 'FAIL'}",
                  f"- 開始：{r['started_at']}；結束：{r['ended_at']}；耗時：{r['duration_ms']} ms"]
        if r.get("error"):
            lines.append(f"- 錯誤：{r['error']}")
        for k, v in r["checks"].items():
            lines.append(f"- {k}：{'OK' if v else 'FAIL'}")
        lines.append("- 詳細：" + json.dumps(r["details"], ensure_ascii=False))
        lines.append(f"- bridge log 證據：`evidence/{r['id']}-bridge.log`")
    (OUT / "acceptance-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[{now_iso()}] ALL_PASSED={summary['all_passed']}")
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
