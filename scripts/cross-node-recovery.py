"""跨机「执行节点真掉线 → 任务回收重派」验收（真拓扑，不 mock）。

前置：
    powershell -ExecutionPolicy Bypass -File scripts\\cross-node-recovery.ps1 -Sync -Up
用法：
    python scripts/cross-node-recovery.py

流程：
    1) 负控：活节点上跑 22s 长任务，第 12s 检查仍在 running、attempts 不涨、无 requeued 事件
    2) 正例：再交一个 25s 任务到 Kali，确认 running 后起 Windows Agent，再 kill 掉 Kali Agent
       - 断言：kill 后 <=10s 任务回到 pending/queued（不是永久 running）
       - 断言：attempts 1->2，dispatch_log 有 requeued（node=rec-kalinode）
       - 断言：最终由 rec-winnode 接手 done，输出带原 echo
    3) 全过程 state/事件/耗时写入 docs/evidence/cross-node-recovery-20261206/recovery.json

退出码：0 全部通过；1 有断言失败（失败项也写进 JSON 的 checks）。
"""
from __future__ import annotations

import json
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CTRL = "https://127.0.0.1:18100"
TLS = ROOT / ".state" / "tls"
EVID = ROOT / "docs" / "evidence" / "cross-node-recovery-20261206"
OUT = EVID / "recovery.json"
KALI = "kali@192.168.70.145"
WIN_AGENT_PORT = 17100
NEGATIVE_SECONDS = 22
POSITIVE_SECONDS = 25
NEGATIVE_CHECK_AT = 12.0
RECOVERY_DEADLINE_S = 10.0

ctx = ssl.create_default_context(cafile=str(TLS / "ca.crt"))
ctx.load_cert_chain(str(TLS / "win.crt"), str(TLS / "win.key"))
R: dict = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "ctrl": CTRL, "checks": []}


def check(name: str, ok: bool, detail=None) -> bool:
    R["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if detail is None else f"  {detail}"), flush=True)
    return ok


def get(path: str, timeout=10):
    with urllib.request.urlopen(CTRL + path, context=ctx, timeout=timeout) as r:
        return json.loads(r.read().decode())


def post(path: str, payload, timeout=20):
    req = urllib.request.Request(CTRL + path, data=json.dumps(payload).encode(),
                                headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as r:
        return json.loads(r.read().decode())


def state() -> dict:
    return get("/control/state")


def node_alive(node_id: str) -> bool:
    return any(n["node_id"] == node_id and n.get("alive") for n in state()["nodes"])


def task(task_id: str) -> dict:
    return get(f"/control/tasks/{task_id}")


def submit(cap: str, payload: dict, timeout: float = 120) -> str:
    return post("/control/tasks", {"required_caps": {"cap_ids": [cap]}, "input": payload,
                                  "timeout": timeout})["task_id"]


def wait_until(predicate, timeout: float, interval: float = 0.1):
    """返回 (是否满足, 耗时秒)。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if predicate():
            return True, round(time.time() - t0, 3)
        time.sleep(interval)
    return False, round(time.time() - t0, 3)


def wait_running(task_id: str, timeout=20.0) -> dict | None:
    ok, elapsed = wait_until(lambda: task(task_id).get("status") == "running", timeout)
    return {"ok": ok, "elapsed_s": elapsed, "record": task(task_id)}


def events_for(task_id: str) -> list[dict]:
    return [e for e in state()["dispatch_log"] if e.get("task") == task_id]


def stop_win_agent() -> None:
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"(Get-NetTCPConnection -LocalPort {WIN_AGENT_PORT} -State Listen -ErrorAction SilentlyContinue)"
                    " | Select-Object -ExpandProperty OwningProcess -Unique"
                    " | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }"],
                   capture_output=True, text=True)


def start_win_agent() -> None:
    cmd = [sys.executable, "scripts/start_bg.py", ".state/logs/rec-agent-win.log", sys.executable, "-u",
           "-m", "cluster", "agent", "--node-id", "rec-winnode", "--port", str(WIN_AGENT_PORT),
           "--control", "https://127.0.0.1:18100", "--tls-dir", ".state/tls", "--cert-name", "win",
           "--mesh-ip", "192.168.70.1", "--advertise", f"https://192.168.70.1:{WIN_AGENT_PORT}",
           "--plugins", "examples/plugins", "--worker-cpu-s", "180", "--watchdog-stuck-s", "180"]
    subprocess.run(cmd, cwd=str(ROOT), check=True, capture_output=True, text=True)


def kill_kali_agent() -> dict:
    t0 = time.time()
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", KALI,
                        "fuser -k -9 17200/tcp 2>/dev/null || true; sleep 0.3; "
                        "ss -ltnp 2>/dev/null | grep -c ':17200' || echo 0"],
                       capture_output=True, text=True, encoding="utf-8")
    return {"at": round(t0, 3), "rc": p.returncode, "out": (p.stdout or "").strip()[:300],
            "err": (p.stderr or "").strip()[:300]}


def reset_topology() -> dict:
    """复位拓扑：控制面 + Kali Agent（上一轮验收会 kill 掉 Kali Agent）。"""
    p = subprocess.run(["powershell", "-ExecutionPolicy", "Bypass", "-File",
                        "scripts/cross-node-recovery.ps1", "-Up"],
                       cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    return {"rc": p.returncode, "out": (p.stdout or "")[-600:], "err": (p.stderr or "")[-600:]}


def main() -> int:
    EVID.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- 拓扑复位
    R["topology_reset"] = reset_topology()
    kali_ok, kali_wait = wait_until(lambda: node_alive("rec-kalinode"), 30)
    check("拓扑复位：rec-kalinode 已注册", kali_ok, {"wait_s": kali_wait, "rc": R["topology_reset"]["rc"]})

    # ---------------------------------------------------------------- 基线
    stop_win_agent()
    # 进程被杀后控制面还会把节点当 alive 到 TTL 到点；等它真的从节点表消失，
    # 否则负控任务可能被派给一个已死节点（会引入 dispatch-failed 噪声）。
    gone, gone_wait = wait_until(lambda: not node_alive("rec-winnode"), 20)
    check("Windows Agent 已停且在节点表消失（负控只留一个节点）", gone, {"wait_s": gone_wait})
    st = state()
    R["baseline"] = {"router": st["router"], "nodes": {n["node_id"]: n["alive"] for n in st["nodes"]},
                     "caps_rec_kali": [c["cap_id"] for c in st["capabilities"] if c["node_id"] == "rec-kalinode"]}
    check("控制面可达且 quorum=1", st["router"]["quorum"] == 1, st["router"])
    check("rec-kalinode 在线且带 skill:sleep",
          node_alive("rec-kalinode") and "skill:sleep@1.0.0" in R["baseline"]["caps_rec_kali"],
          R["baseline"]["caps_rec_kali"])

    # ---------------------------------------------------------------- 负控
    neg_id = submit("skill:sleep@1.0.0", {"seconds": NEGATIVE_SECONDS, "echo": "negative-live-node"}, timeout=120)
    neg_run = wait_running(neg_id)
    check("负控任务进入 running", neg_run["ok"], neg_run)
    t_run = time.time()
    R["negative"] = {"task": neg_id, "run": neg_run, "checked_at_s": None}
    time.sleep(NEGATIVE_CHECK_AT)
    neg_rec = task(neg_id)
    pids = subprocess.run(["ssh", "-o", "BatchMode=yes", KALI,
                           "ps -eo pid,etime,cmd | grep '[w]orker_runner' | head -3 || true"],
                          capture_output=True, text=True, encoding="utf-8")
    R["negative"].update({
        "checked_at_s": round(time.time() - t_run, 2),
        "status": neg_rec.get("status"),
        "attempts": neg_rec.get("attempts"),
        "node": neg_rec.get("node_id"),
        "requeued_events": [e for e in events_for(neg_id) if e["event"] == "requeued"],
        "kali_worker_seen": (pids.stdout or "").strip()[:200],
    })
    check("负控：12s 时活节点的长任务仍在 running", neg_rec.get("status") == "running", neg_rec.get("status"))
    # 首次提交的任务记录里本来就没有 attempts 字段（只有被回收时才置 2），所以 None 也是"未增长"
    check("负控：attempts 未增长（无或 =1）", int(neg_rec.get("attempts") or 0) <= 1, neg_rec.get("attempts"))
    check("负控：没有 requeued 事件", not R["negative"]["requeued_events"])
    ok_done, neg_done_s = wait_until(lambda: task(neg_id).get("status") in ("done", "failed"), 45)
    R["negative"].update({"final": task(neg_id), "finished_after_check_s": neg_done_s})
    check("负控任务自己跑完（done，未被抢）", ok_done and task(neg_id).get("status") == "done",
          task(neg_id).get("status"))

    # ---------------------------------------------------------------- 正例
    pos_id = submit("skill:sleep@1.0.0", {"seconds": POSITIVE_SECONDS, "echo": "positive-node-loss"}, timeout=150)
    pos_run = wait_running(pos_id)
    check("正例任务进入 running", pos_run["ok"], pos_run.get("record"))
    dispatch_ts = time.time()
    R["positive"] = {"task": pos_id, "run": pos_run, "dispatch_at": dispatch_ts,
                     "state_before_kill": None, "kill": None, "recovery": None, "final": None}

    start_win_agent()
    ok_win, win_wait = wait_until(lambda: node_alive("rec-winnode"), 15)
    check("Windows Agent 已上线（接手方就绪）", ok_win, {"wait_s": win_wait})
    R["positive"]["state_before_kill"] = {
        "nodes": {n["node_id"]: n["alive"] for n in state()["nodes"]},
        "task": task(pos_id),
    }

    R["positive"]["kill"] = kill_kali_agent()
    kill_ts = time.time()
    R["positive"]["kill"]["t"] = kill_ts

    # 「回到 pending」是瞬态：回收后分派循环 0.3s 内就会把任务派给存活节点，
    # 因此稳定的观测点是 dispatch_log 的 requeued 事件 + attempts 增长。
    ok_req, req_s = wait_until(
        lambda: any(e["event"] == "requeued" for e in events_for(pos_id)), 30, interval=0.05)
    status_now = task(pos_id).get("status")
    R["positive"]["recovery"] = {
        "status_after": status_now,
        "requeued_seen": ok_req,
        "latency_from_kill_s": round(req_s, 2),
        "latency_from_dispatch_s": round(time.time() - dispatch_ts, 2),
        "record": task(pos_id),
        "requeued_events": [e for e in events_for(pos_id) if e["event"] == "requeued"],
    }
    check("掉线后任务被回收重派（dispatch_log 有 requeued）", ok_req, status_now)
    check(f"恢复时延 <= {RECOVERY_DEADLINE_S:.0f}s（从 kill 起算）",
          ok_req and req_s <= RECOVERY_DEADLINE_S, {"latency_s": req_s})
    check("attempts 1->2", int(task(pos_id).get("attempts") or 0) == 2, task(pos_id).get("attempts"))
    requeued = R["positive"]["recovery"]["requeued_events"]
    check("dispatch_log 有 requeued 事件（node=rec-kalinode）",
          bool(requeued) and requeued[0].get("node") == "rec-kalinode", requeued)

    ok_final, final_s = wait_until(lambda: task(pos_id).get("status") in ("done", "failed"), 90, interval=0.2)
    rec = task(pos_id)
    R["positive"]["final"] = {"record": rec, "waited_s": final_s}
    check("被 rec-winnode 接手并 done", ok_final and rec.get("status") == "done"
          and rec.get("node_id") == "rec-winnode", {"status": rec.get("status"), "node": rec.get("node_id")})
    out = rec.get("output") or {}
    if isinstance(out, str):
        try:
            out = json.loads(out)
        except json.JSONDecodeError:
            out = {}
    R["positive"]["final"]["output"] = out
    check("接手执行的是原任务（echo 一致）", out.get("echo") == "positive-node-loss", out)

    # ---------------------------------------------------------------- 落盘
    R["state_after"] = {"nodes": {n["node_id"]: n["alive"] for n in state()["nodes"]},
                        "tasks": {t["id"]: {"status": t["status"], "node": t.get("node_id"),
                                            "attempts": t.get("attempts")} for t in state()["tasks"]},
                        "dispatch_log_tail": state()["dispatch_log"][-12:]}
    R["ok"] = all(c["ok"] for c in R["checks"])
    OUT.write_text(json.dumps(R, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n{'ALL PASS' if R['ok'] else 'FAILED'}  ->  {OUT}")
    return 0 if R["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())