# CLUSTER-7 / CLUSTER-8 口径兑现报告（按 Router 护栏逐条）

本报告只回答护栏要求，不重复“已完成”。原始证据在
`docs/evidence/cluster-7/20261130T062224Z/` 与 `docs/evidence/cluster-8/20261130T1440/`。

## CLUSTER-7

### ① `max_workers` 准入逻辑是否原样

- `cluster/policy.py` 从提交 `5127ddd` 到当前 HEAD 的 diff 为**空**：`policy-diff.txt`。
- `l1_agent.submit_task` 仍先 `admission_ok(self.metrics, self.policy)`，再创建 worker；
  没有新增/绕过任何 max_workers 判断：`admission-code.txt`。
- `selfcheck` 的“L2/L5 准入控制”仍 PASS；46 tests OK。

### ② “无残留进程”是主动 kill / Job Object 关闭后的实测，还是等超时？

- 代码路径：父进程检测到超限 → `proc.kill()` → `sandbox.close()`（Windows `CloseHandle` 触发
  Job Object `KILL_ON_JOB_CLOSE`，连 skill 子进程一起回收）；不是等 GC/超时。
- 内存超限任务 `t-e3760869`：elapsed **1.22s**，wall 上限 40s；pid **63184** 事后 `Get-Process` = `gone`。
- CPU 超限任务 `t-7aed6ecf`：elapsed **2.2s**，wall 上限 40s；pid **58908** = `gone`。
- 正常任务 `t-9404a123`：pid **61912** = `gone`。
- 两并发任务 pids **66496 / 54496** = `gone`。
- 复测 Job 内 pids **55460 / 49488** = `gone`。
- 全部见 `pids-gone.txt`（7 个 pid 前后对照）。

### ③ 超限 failed 的 reason 是否指到具体限制值

- 内存：`worker_memory_limit: limit=64MB observed=69.6MB backend=job-object`；
  复测 `observed=69.5MB ... pids=[55460,49488]`（`memhog-reason.json`）。
- CPU：`worker_cpu_limit: limit=2.00s observed=2.14s backend=job-object`（`cpuhog-reason.json`）。
- “谁触发”：reason 里的 `pids` 是 Job 内进程列表；任务详情带 `node_id=selftest-node`、
  `worker_id`、`cap_id=skill:selftest-memhog/cpuhog`。限制值、实测值、backend 都在同一行。

### CLUSTER-7 没测

- Linux rlimit 分支未在本机跑（本机 Windows）。
- 不是容器级：无独立根文件系统/网络命名空间。
- 未测并发数超过 max_workers 的排队长尾。

## CLUSTER-8

### ① worktree 是否只落在 `.state/worktrees/`

- 是。`testrepo-worktrees.txt` 中所有任务 worktree 都是
  `S:/cluster/.state/worktrees/<task_id>`；主仓库单独一行。
- 传入 `worktree_base=S:\cluster\.state\not-worktrees` 时被拒绝：
  `worktree 根只允许 .state/worktrees`（`worktree-refusals.json` 的 `outside_base`）。

### ② 有没有动仓库 HEAD、历史或已存在分支

- 测试仓库 `main` HEAD 任务前后都是 `d6427db2fde417a9b82ce3d6c00e53d765bfd50b`：
  `testrepo-head.txt`。
- `git status --porcelain` 为空：`testrepo-status.txt`。
- 已有分支 `feature-a`、`feature-b` 仍在：`testrepo-branches.txt`；只新增 `task/<id>`。
- `git worktree add -b` 只创建新分支/worktree，不 checkout 主仓库、不改历史。

### ③ `task/<id>` 撞名时行为

- **拒绝，不覆盖**：`task/conflict-test` 已存在时
  `TaskWorkspaceError: 分支已存在，拒绝覆盖: task/conflict-test`。
- worktree 目录已存在同样拒绝：`worktree 目录已存在，拒绝覆盖`。
- 见 `worktree-refusals.json`。

### ④ 清理命令是否显式、有没有自动删

- 显式：`python -m cluster worktree remove --repo <repo> --task <id>
  [--delete-branch] [--delete-artifacts]`。
- 不传 `--delete-branch` / `--delete-artifacts` 只删 worktree；代码里没有自动清理。
- 实测删除 worktree + 分支 + 产物：`worktree-cleanup.json`。

### CLUSTER-8 没测

- 只测 Windows + `.state/testrepo` 测试仓库；Linux/真实用户仓库未跑。
- 不做自动 merge/PR/rebase；未测大仓库/submodule/LFS/非 ASCII 路径。