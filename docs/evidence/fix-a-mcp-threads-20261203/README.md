# 修复 A：MCP 适配器偶发 `can't start new thread`

## 现象

Kali 真实实例上 `mcp:full/resources@1.0.0` 偶发失败，错误为
`can't start new thread`（一次出现后又连续 3 次成功，不可按请求复现）。
把小预算节点（`--worker-mem-mb 32/64`）作为唯一候选时，失败变成稳定可复现：
`before-fix-32mb.json` → 10 个任务 **5 个失败**，全部是
`worker_memory_limit: limit=32MB signal=MemoryError backend=rlimit`。

## 根因（实测数据）

1. `worker_runner` 里 `RLIMIT_AS` 是**虚拟内存**上限；CPython 默认线程栈 **8MB**。
2. MCP 适配器每个 server 起 2 个读线程（reader / stderr），再叠加 glibc 的
   **每线程 64MB malloc arena**。
3. 单进程手动复现（256MB 预算、未做任何优化）：
   `VmSize 37MB`、**`VmPeak 102MB`**（起 MCP 子进程时 fork/exec 瞬时翻倍），
   此时线程创建即失败 —— 说明预算被虚拟内存峰值吃穿，而不是真有 100MB 常驻。

## 修法（3 处，均在 worker 进程侧）

| 位置 | 改动 |
|---|---|
| `cluster/worker_runner.py` | 启动即 `threading.stack_size(512*1024)`（降低每线程 8MB→0.5MB），并把 `thread_stack_kb` 写进结果 limits |
| `cluster/l1_agent.py` | 给 worker 进程设 `MALLOC_ARENA_MAX=2`（限制 glibc arena）；`--worker-mem-mb` 低于 **128MB 时钳制并告警**（实测 96MB 可用、64MB 不可用） |
| `cluster/l4_adapters.py` | `Thread.start()` 失败时抛出**指名限额**的错误（`MCP server <name>: 线程创建失败…；worker 内存预算可能过小`），不再只留一句 `can't start new thread` |

## 验证（Kali，唯一候选节点 k2-tiny，预算请求 32MB）

| 阶段 | 结果 | 文件 |
|---|---|---|
| 修复前 | 10 个任务 **5 失败** | `before-fix-32mb.json` |
| 修复后 | 10 个任务 **0 失败**（预算被钳到 128MB 并告警） | `after-fix-32mb.json` |
| 预算下限实测（含 arena 限制） | 192/128/96MB 成功；**64MB 失败** | `mem-floor-with-arena-cap.txt` |

仓库回归：`46 tests OK`；`selfcheck 9/9`。

## 说明

- 这是**防御性 + 下限**修复：原始偶发场景无法按请求稳定复现，但用小预算节点可稳定复现同一根因。
- 没有改准入/`max_workers`；128MB 以下只是被钳制并显式告警，不会被静默接受。
- Windows 侧不受影响（Job Object 走另一条路径，`MALLOC_ARENA_MAX` 无意义但无害）。
