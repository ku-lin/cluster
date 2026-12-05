"""跨机 quorum 冒烟：稳态耗时 / kill 副本 / 同步负例。

用法（先 scripts/cross-quorum.ps1 -Up）：python scripts/cross-quorum-test.py
环境变量：XQ_CONTROL / XQ_GATEWAY / XQ_UI_STATE
"""
from __future__ import annotations

import json
import os
import subprocess
import ssl
import time
import urllib.request
from pathlib import Path

ROOT = Path(r"S:\cluster")
CTRL = os.environ.get("XQ_CONTROL", "https://127.0.0.1:18502")
GW = os.environ.get("XQ_GATEWAY", "http://127.0.0.1:18550")
TOKEN = (Path(os.environ.get("XQ_UI_STATE", str(ROOT / ".state/ui-xq"))) / "token").read_text(encoding="utf-8").strip()
OUT = ROOT / ".cache" / "cross-quorum2.json"
ctx = ssl.create_default_context(cafile=str(ROOT / ".state/tls/ca.crt"))
ctx.load_cert_chain(str(ROOT / ".state/tls/win.crt"), str(ROOT / ".state/tls/win.key"))
R: dict = {}


def get(base, path, timeout=15):
    with urllib.request.urlopen(base + path, context=ctx, timeout=timeout) as r:
        return json.loads(r.read().decode())


def post(base, path, payload, timeout=30):
    req = urllib.request.Request(base + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as r:
        return json.loads(r.read().decode())


def gw(path, payload=None, timeout=180):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(GW + path, data=data,
                                 headers={"Authorization": "Bearer " + TOKEN,
                                          "Content-Type": "application/json"},
                                 method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def submit(cap, payload, wait=60):
    t = post(CTRL, "/control/tasks", {"required_caps": {"cap_ids": [cap]}, "input": payload, "timeout": 120})
    tid = t["task_id"]
    t0 = time.time()
    while time.time() - t0 < wait:
        rec = get(CTRL, f"/control/tasks/{tid}")
        if rec.get("status") in ("done", "failed", "cancelled"):
            return {"id": tid, "status": rec["status"], "node": rec.get("node_id"),
                    "elapsed_ms": round(float(rec.get("elapsed_ms") or 0), 1),
                    "wall_ms": round((time.time() - t0) * 1000, 1)}
        time.sleep(0.2)
    return {"id": tid, "status": "timeout"}


def save():
    OUT.write_text(json.dumps(R, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


st = get(CTRL, "/control/state")
R["replicas"] = {"quorum": st["router"]["quorum"], "peers": st["router"]["peers"],
                 "nodes": {n["node_id"]: {"alive": n["alive"], "caps": n["caps"]} for n in st.get("nodes", [])}}

# 稳态：每类 3 次，记录耗时
R["steady"] = []
for i in range(3):
    for case, cap, payload in (
        ("kali_only", "skill:kalisys@1.0.0", {}),
        ("win_only", "skill:winsys@1.0.0", {}),
        ("common", "skill:uppercase@1.0.0", {"text": f"xq2-{i}"}),
    ):
        R["steady"].append({"case": case, **submit(cap, payload)})
    save()

# kill Kali 的 k2 副本
k = subprocess.run(["ssh", "-o", "BatchMode=yes", "kali@192.168.70.145",
                    "pid=$(ss -ltnp | grep ':18501' | grep -o 'pid=[0-9]*' | cut -d= -f2 | head -1); "
                    "[ -n \"$pid\" ] && kill -9 $pid; echo killed=$pid"],
                   capture_output=True, text=True, encoding="utf-8")
R["kill_k2"] = (k.stdout or "").strip()
time.sleep(2)
R["after_kill_replicas"] = {}
for u in ("https://127.0.0.1:18502", "https://192.168.70.145:18500"):
    s = get(u, "/control/state")
    R["after_kill_replicas"][u] = {"node_id": s["router"]["node_id"], "quorum": s["router"]["quorum"]}
R["after_kill"] = []
for cap, payload in (("skill:kalisys@1.0.0", {}), ("skill:winsys@1.0.0", {}), ("skill:uppercase@1.0.0", {"text": "after-kill"})):
    R["after_kill"].append({"cap": cap, **submit(cap, payload)})
save()

# 同步负例：Kali 目标目录只读（0555 root）
bad_roots = {"xm-winnode": r"S:\cluster\.state\workspaces\xm-bad",
             "xm-kalinode": "/home/kali/cluster-test/workspaces/xm-bad-locked"}
gw("/api/workspaces", {"name": "xm-bad", "policy": "newest", "seed": True, "roots": bad_roots})
time.sleep(10)
ws = gw("/api/workspaces")
row = next((x for x in ws.get("items", []) if x.get("name") == "xm-bad"), None)
R["bad_sync"] = {"last_run": row and row.get("last_run"), "last_status": row and row.get("last_status")}
if row and row.get("last_run"):
    run = gw(f"/api/workspace/sync/status?run_id={row['last_run']}").get("run") or {}
    R["bad_sync"].update({
        "status": run.get("status"),
        "counts": run.get("counts"),
        "nodes": {kk: {"status": v.get("status"), "written": v.get("written"),
                       "errors": (v.get("errors") or [])[:2]}
                  for kk, v in (run.get("nodes") or {}).items()},
        "error": run.get("error"),
        "failed_items": [{"path": i["path"], "error": (i.get("error") or "")[:160]}
                         for i in (run.get("items") or []) if i.get("error")][:3],
    })
save()
print(json.dumps(R, ensure_ascii=False, indent=1)[:4000])