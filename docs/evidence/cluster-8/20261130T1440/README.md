# CLUSTER-8 任务级 Git worktree 验收（2026-11-30）

## 口径（已按 Router 批准）

- 只对显式带 `workspace_repo` 的任务启用；每任务 `git worktree add .state/worktrees/<task_id>`，
  分支 `task/<task_id>`，worker 进程 cwd 指向该 worktree。
- worktree 根**只允许** `.state/worktrees/`；分支已存在 / 目录已存在一律拒绝，不覆盖。
- 产物目录可配置：Agent `--artifact-base`（默认 `.state/artifacts`），每任务 `<base>/<task_id>`。
- 不自动删除；清理只走 `python -m cluster worktree remove --task <id> [--delete-branch] [--delete-artifacts]`。

## 实测（测试仓库 `.state/testrepo`，不是用户仓库）

- 基线：`main` HEAD `d6427db2fde417a9b82ce3d6c00e53d765bfd50b`，已有分支 `feature-a`、`feature-b`。
- 两个并发任务：
  - `t-b293e069` → cwd `S:\cluster\.state\worktrees\t-b293e069`，branch `task/t-b293e069`
  - `t-2f81bc48` → cwd `S:\cluster\.state\worktrees\t-2f81bc48`，branch `task/t-2f81bc48`
  - 两者都 done；`two-responses.json`
- 并发进程：两个 running worker pid `55168` / `46268`，limits `{mem_mb:128,cpu_s:10,wall_s:40}`；
  任务 `t-9e588d75` / `t-f2224286`（hold 6s），`concurrent-workers.json`。
- 产物互不覆盖：`artifact-t-b293e069.txt` 与 `artifact-t-f2224286.txt` 内容各自指向自己的 cwd/branch。
- 修 cwd 环境泄漏后的复测：`t-25d0a0a1` → worktree/分支/产物齐全，`final-after-env-fix.json`。
- HEAD 不变：任务前后都是 `d6427db...`；`head-branches-before.txt`、`head.txt`。
- 已有分支不变：`feature-a`、`feature-b` 仍在；新增只有 `task/<id>`（`branches-after.txt`）。
- 拒绝覆盖：
  - 已有分支 `task/conflict-test` → `TaskWorkspaceError: 分支已存在，拒绝覆盖`；
  - 已有目录 `.state/worktrees/dir-conflict` → `worktree 目录已存在，拒绝覆盖`；
  - 根不在 `.state/worktrees` → `worktree 根只允许 .state/worktrees`；
  - 见 `refusals.json`。
- 显式清理：
  `python -m cluster worktree remove --repo .state/testrepo --task t-9e588d75 --delete-branch --delete-artifacts`
  返回 worktree/branch/artifacts 三项删除；不传 `--delete-branch` / `--delete-artifacts` 则只删 worktree。
  见 `cleanup.json`。

## 没测 / 不在口径内

- 本机只测 Windows + 测试仓库；Linux / 真实用户仓库未跑。
- 不做自动 merge / PR / rebase / 推送；`task/<id>` 分支只创建，不合并。
- 不自动删除 worktree/分支/产物；也不清理所有历史任务（需要显式逐条 remove）。
- 未测超大仓库、submodule、LFS、非 ASCII 路径、并发数 > max_workers 的排队行为。

## 复现

```powershell
# 测试仓库
git init -b main .state/testrepo
git -C .state/testrepo commit --allow-empty -m base
# Agent 端（selftest 能力只在 CLUSTER_WORKER_SELFTEST=1 时出现）
$env:CLUSTER_WORKER_SELFTEST="1"
python -m cluster agent --node-id selftest-node --port 17200 --control https://127.0.0.1:18100 `
  --tls-dir .state/tls --cert-name win --plugins examples/plugins --worker-mem-mb 128 --worker-cpu-s 10
# Router：
# run skill:selftest-worktree@1.0.0 {"workspace_repo":"S:/cluster/.state/testrepo","hold_s":6}
```