"""回归测试：2026-12-03 三项修复（无需网络/外部进程）。

1) watchdog 心跳：长 sleep 不误杀、真冻结会杀、超 wall 会杀
2) 分派：坏地址降级、冷却节点跳过、同一轮换节点重试
3) worker 预算：低内存钳制、线程栈缩小、MCP 线程失败报指名限额
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cluster import l1_agent, l2_control, l4_adapters, worker_runner  # noqa: E402
from cluster.l1_agent import Agent, Worker, watchdog_decision  # noqa: E402
from cluster.policy import AdmissionPolicy  # noqa: E402


class TestWatchdogHeartbeat(unittest.TestCase):
    """复现 cluster-9 的误杀场景：长 sleep 的合法任务不应被杀。"""

    def _worker(self, started: float) -> Worker:
        w = Worker("t-test")
        w.status = "running"
        w.pid = 1234
        w.started_at = started
        return w

    def test_long_sleep_with_heartbeat_is_not_killed(self):
        now = 1000.0
        w = self._worker(now)
        # 首轮建立基线（CPU 0s、心跳 mtime 1）
        self.assertIsNone(watchdog_decision(w, 0.0, 1.0, now, 3.0, 0.0))
        # 之后 5 秒：CPU 完全不动（合法 sleep），但心跳每轮前进
        for i in range(1, 6):
            reason = watchdog_decision(w, 0.0, 1.0 + i, now + i, 3.0, 0.0)
            self.assertIsNone(reason, f"睡眠任务在第 {i}s 被误杀: {reason}")

    def test_frozen_worker_is_killed(self):
        now = 1000.0
        w = self._worker(now)
        watchdog_decision(w, 0.0, 1.0, now, 3.0, 0.0)
        reason = None
        for i in range(1, 5):
            # 心跳 mtime 不再变化 = 进程被挂起/死锁
            reason = watchdog_decision(w, 0.0, 1.0, now + i, 3.0, 0.0)
            if reason:
                break
        self.assertIsNotNone(reason)
        self.assertIn("watchdog_stuck", reason)
        self.assertIn("heartbeat_age", reason)
        self.assertIn("limit=3.0s", reason)

    def test_runaway_wall_limit(self):
        now = 1000.0
        w = self._worker(now - 10)
        watchdog_decision(w, 0.0, 1.0, now, 30.0, 5.0)
        reason = watchdog_decision(w, 0.0, 1.0, now, 30.0, 5.0)
        self.assertIsNotNone(reason)
        self.assertIn("watchdog_runaway", reason)

    def test_cpu_progress_also_counts(self):
        now = 1000.0
        w = self._worker(now)
        watchdog_decision(w, 0.0, 1.0, now, 3.0, 0.0)
        # 心跳不前进，但 CPU 每轮增加 0.1s —— 不算卡死
        for i in range(1, 5):
            self.assertIsNone(watchdog_decision(w, 0.1 * i, 1.0, now + i, 3.0, 0.0))


class TestDispatchRetryAndCooldown(unittest.TestCase):
    """复现 fix-b：死节点不该把任务拖进 5s 队列循环。"""

    def _control(self) -> "l2_control.ControlNode":
        return l2_control.ControlNode(node_id="t-router", host="127.0.0.1", port=0, policy=AdmissionPolicy())

    def _node(self, node_id: str, url: str) -> dict:
        return {"node_id": node_id, "url": url, "urls": [url], "os": "linux", "alive": True}

    def test_bad_url_sorted_last(self):
        c = self._control()
        node = self._node("n1", "https://mesh:1")
        node["urls"] = ["https://mesh:1", "https://lan:1"]
        c._bad_urls[("n1", "https://mesh:1")] = time.time()
        self.assertEqual(c._candidate_urls(node)[0], "https://lan:1")

    def test_cooled_node_is_skipped(self):
        c = self._control()
        good, dead = self._node("good", "https://lan:1"), self._node("dead", "https://dead:1")
        cap = l4_adapters.Capability if False else None  # noqa: F841 - 仅为可读
        from cluster.l3_capability import Capability
        caps = []
        for n in (good, dead):
            cap = Capability(cap_id="skill:upper@1.0.0", kind="skill", name="upper", version="1.0.0")
            cap.node_id = n["node_id"]
            caps.append(cap)
        with mock.patch.object(c, "registry_caps", return_value=caps), \
                mock.patch.object(c, "nodes", return_value=[good, dead]), \
                mock.patch.object(c, "metrics_of", return_value={"cpu_percent": 0.0, "mem_percent": 0.0,
                                                                 "workers": 0, "max_workers": 4}):
            # dead 打分更低（负载同为 0）时本来可能被选中；冷却后必须落到 good
            c._node_cooldown["dead"] = time.time() + 60
            picked, _ = c.pick_node({"required_caps": {"cap_ids": ["skill:upper@1.0.0"]}})
            self.assertEqual(picked["node_id"], "good")

    def test_dispatch_retries_another_node_same_tick(self):
        c = self._control()
        good, dead = self._node("good", "https://lan:1"), self._node("dead", "https://dead:1")
        from cluster.l3_capability import Capability
        caps = []
        for n in (good, dead):
            cap = Capability(cap_id="skill:upper@1.0.0", kind="skill", name="upper", version="1.0.0")
            cap.node_id = n["node_id"]
            caps.append(cap)
        c.submit_task({"required_caps": {"cap_ids": ["skill:upper@1.0.0"]}, "input": {"text": "x"}, "timeout": 5})

        def fake_request(url, payload, **kwargs):
            if url.startswith("https://dead"):
                raise l2_control.httpjson.HttpError("unreachable")
            return {"accepted": True, "node_id": "good", "worker_id": "w-1", "cap_id": "skill:upper@1.0.0"}

        with mock.patch.object(c, "registry_caps", return_value=caps), \
                mock.patch.object(c, "nodes", return_value=[dead, good]), \
                mock.patch.object(c, "metrics_of", return_value={"cpu_percent": 0.0, "mem_percent": 0.0,
                                                                 "workers": 0, "max_workers": 4}), \
                mock.patch.object(l2_control.httpjson, "request_json", side_effect=fake_request), \
                mock.patch.object(l2_control.httpjson, "get_json", side_effect=l2_control.httpjson.HttpError("down")):
            events = c.dispatch_once()
        kinds = [e["event"] for e in events]
        self.assertIn("dispatched", kinds)
        failed = [e for e in events if e["event"] == "dispatch-failed"]
        self.assertTrue(failed, "应先记录一次 dispatch-failed")
        self.assertEqual(failed[0]["node"], "dead")
        self.assertTrue(failed[0]["tried"])
        self.assertIn("elapsed_ms", failed[0], "dispatch-failed 应带耗时")
        self.assertIn("nodes_tried", failed[0], "dispatch-failed 应带已试节点数")
        dispatched = [e for e in events if e["event"] == "dispatched"][0]
        self.assertEqual(dispatched["node"], "good")


class TestStaleRunningRequeue(unittest.TestCase):
    """fix-b 跨机版：执行节点掉线后，running 任务必须退回可重派，不能永久卡住。"""

    def test_running_task_on_dead_node_is_requeued(self):
        c = l2_control.ControlNode(node_id="t-router", host="127.0.0.1", port=0, policy=AdmissionPolicy())
        c.submit_task({"required_caps": {"cap_ids": ["skill:upper@1.0.0"]}, "input": {}, "timeout": 5})
        task_id = c.tasks()[0]["id"]
        c._patch_task(task_id, {"status": "running", "node_id": "gone-node", "worker_id": "w-x",
                                "updated": time.time() - 30})
        with mock.patch.object(c, "nodes", return_value=[]), \
                mock.patch.object(c, "registry_caps", return_value=[]):
            events = c.dispatch_once()
        requeued = [e for e in events if e["event"] == "requeued"]
        self.assertEqual(len(requeued), 1)
        self.assertEqual(requeued[0]["node"], "gone-node")
        # 回收后被同一轮继续尝试分派；没有可用节点时会记为 queued —— 关键是"不再是 running 且可重派"
        self.assertIn(c.tasks()[0]["status"], ("pending", "queued"))

    def test_running_task_on_live_node_is_kept(self):
        c = l2_control.ControlNode(node_id="t-router", host="127.0.0.1", port=0, policy=AdmissionPolicy())
        c.submit_task({"required_caps": {"cap_ids": ["skill:upper@1.0.0"]}, "input": {}, "timeout": 5})
        task_id = c.tasks()[0]["id"]
        c._patch_task(task_id, {"status": "running", "node_id": "live-node", "worker_id": "w-x",
                                "updated": time.time() - 30})
        with mock.patch.object(c, "nodes", return_value=[{"node_id": "live-node", "alive": True}]), \
                mock.patch.object(c, "registry_caps", return_value=[]):
            events = c.dispatch_once()
        self.assertFalse([e for e in events if e["event"] == "requeued"])
        self.assertEqual(c.tasks()[0]["status"], "running")


class TestNodeTtl(unittest.TestCase):
    """节点注册 TTL 可配：控制面据此判死，跨机接管验收需要秒级发现掉线。"""

    def test_default_ttl_is_15s(self):
        self.assertEqual(Agent(node_id="n").node_ttl, 15.0)

    def test_ttl_never_drops_below_two_heartbeats(self):
        # TTL 短于心跳周期会让节点在线/离线闪烁，活节点的任务会被误回收
        self.assertEqual(Agent(node_id="n", heartbeat_interval=5.0).node_ttl, 15.0)
        self.assertEqual(Agent(node_id="n", node_ttl=1.0, heartbeat_interval=5.0).node_ttl, 10.0)
        self.assertEqual(Agent(node_id="n", node_ttl=4.0, heartbeat_interval=1.0).node_ttl, 4.0)

    def test_registration_payload_carries_configured_ttl(self):
        a = Agent(node_id="n", node_ttl=5.0, heartbeat_interval=1.0, control_urls=["http://127.0.0.1:1"])
        with mock.patch.object(l1_agent.httpjson, "request_json") as req:
            a._register(initial=False)
        payload = req.call_args[0][1]
        self.assertEqual(payload["ttl"], 5.0)


class TestWorkerBudget(unittest.TestCase):
    """复现 fix-a：预算过小时线程创建失败。"""

    def test_low_budget_is_clamped_to_128mb(self):
        a = Agent(node_id="n", worker_mem_mb=32)
        self.assertEqual(a.worker_mem_mb, 128)

    def test_normal_budget_kept(self):
        a = Agent(node_id="n", worker_mem_mb=512)
        self.assertEqual(a.worker_mem_mb, 512)

    def test_thread_stack_is_reduced(self):
        size = worker_runner._shrink_thread_stack()
        self.assertEqual(size, 512 * 1024)
        # 恢复默认，避免影响同进程其它测试
        import threading
        threading.stack_size(0)

    def test_mcp_thread_failure_names_the_limit(self):
        spec = {"name": "full", "version": "1.0.0", "command": ["python", "-c", "pass"]}
        adapter = l4_adapters.McpAdapter(spec, "inline")
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        fake_proc.stdin = fake_proc.stdout = fake_proc.stderr = None
        with mock.patch.object(l4_adapters.subprocess, "Popen", return_value=fake_proc), \
                mock.patch.object(l4_adapters.threading, "Thread",
                                  side_effect=RuntimeError("can't start new thread")):
            with self.assertRaises(RuntimeError) as ctx:
                adapter._ensure()
        self.assertIn("线程创建失败", str(ctx.exception))
        self.assertIn("worker 内存预算", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()