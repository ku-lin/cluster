# Changelog

本仓库的版本号按 [SemVer](https://semver.org/lang/zh-CN/) 解释：`vX.Y.Z` 是**仓库**的发布版本；
`dsh-plugin/package.json` 的版本是**插件包自身**的版本，二者独立维护（首次发布时一一对应）。

## core — 2026-12-06

**跨机执行节点掉线 → 任务回收重派（两机真拓扑，3/3 轮通过）。**

- 控制面 `dispatch_once()` 先跑 `_reap_stale_running()`：任务 `running` 但承载节点已不在 alive 表、
  且 `age > task_stale_s`（10s）时，释放 claim → `pending`、`attempts+1`、落 `requeued` 事件，
  随后由存活节点接手。实测 kill 后 **7.92–8.01s** 回收（dispatch 后 10.17–10.28s），
  最终 `rec-winnode` done 且输出与原任务一致；负控（活节点 22s 长任务）3/3 未被抢。
- Agent 新增 `--node-ttl`（默认 15s）与 `--heartbeat-interval`（默认 5s），并强制
  **`node_ttl ≥ 2 × heartbeat`**：TTL 短于心跳会让节点在 alive/dead 间闪烁，导致活节点任务被误回收
  （本轮负控第一次就实测到，attempts 1→2、任务重复执行）。
- 新增验收资产：`examples/plugins/skills/sleep`（可控时长长任务）、`scripts/cross-node-recovery.ps1`
  （两机拓扑起停/同步）、`scripts/cross-node-recovery.py`（17 条断言 + 证据落盘）。
  证据 `docs/evidence/cross-node-recovery-20261206/`。

**三副本跨机 quorum 首次真跑（Kali 2 + Windows 1，quorum=2，3/3 轮通过）。**

- 稳态 9/9 任务 done（0.4–1.3s）；kill 掉 Kali 上的 `xm-k2` 后，存活两副本仍 `quorum=2`，
  新任务 3/3 done（3.4–4.0s；多出的 ~3s 是对已死副本投票/对齐的超时，后续任务恢复）。
- 同步负例：Kali 目标根指向 `/proc/...`（不可写）→ 该节点 `unreachable`、整轮 `failed`，不报 done。
- `cross-quorum.ps1` 补 UI 网关、状态探测改 CLI；Agent 补 `plugins-extra/{kali,win}`；
  Kali 侧命令改经 `tr -d '\r' | bash -s`（PowerShell 管道会给每行补 CR，`2>&1\r` 会 ambiguous redirect）。
- 证据 `docs/evidence/cross-quorum-20261206/`。

**跨机操作收口：远端命令通道抽公共实现 + 自测，补一份从零到跑通的手册。**

- `scripts/kali-sh.ps1` 成为下发远端 bash 的唯一入口（内置 `tr -d '\r' | bash -s`），
  `cross-quorum.ps1` / `cross-node-recovery.ps1` 改为复用它。
- `scripts/test-kali-sh.ps1`：本地桩断言「字面量 `$` 原样到达远端」（含错误写法负控），
  `-Live` 模式再对真机验远端展开、重定向与 `-Down` 同构循环，共 9 条断言。
- `docs/ops/cross-machine-runbook.md`：起停命令、期望输出、`-Down` 后**两条确认命令**、故障排查表。

## core — 2026-12-03

**已知问题三项修复（各一项一提交，均有 Kali 实测证据）。**

- **MCP 偶发 `can't start new thread`**：根因是 worker 内线程默认 8MB 栈 + glibc 每线程 64MB
  malloc arena 叠加 `RLIMIT_AS`（实测 VmPeak 102MB）。修法：worker 启动即 `threading.stack_size(512KB)`、
  子进程设 `MALLOC_ARENA_MAX=2`、`--worker-mem-mb` 低于 128MB 钳制并告警、线程创建失败抛出指名限额的错误。
  证据 `docs/evidence/fix-a-mcp-threads-20261203/`（修复前 5/10 失败 → 修复后 0/10）。
- **watchdog 误杀长 sleep 任务**：worker 每 0.5s 写心跳文件，watchdog 只在「CPU 与心跳都停」时判卡死；
  新增 `selftest-deadlock`（SIGSTOP 真冻结）用于验证仍会杀。证据 `docs/evidence/fix-c-watchdog-heartbeat-20261203/`
  （长 sleep 8s 从「3s 被杀」→「done」；真冻结 5.3s 被杀，heartbeat_age 4.9s）。
- **kill 副本后 ~40s pending**：两个根因——(a) 分派只试一个 URL 就退回 5s 队列并继续挑死节点；
  (b) 三副本对同一 claim 投票对称互斥。修法：候选地址列表 + 节点冷却 + 同轮换节点重试；
  claim 版本对齐重试、release 不重复写、路由轮询加抖动。证据 `docs/evidence/fix-b-pending-dispatch-20261203/`
  （首任务 90s pending → 0.7s；连续 3 轮 9/9 任务 ≤1.0s）。

## core — 2026-12-02

**Kali 真实实例验证暴露并修复 3 个缺口（Linux 限额语义、partial 重试、启动脚本指标开关）。**

- `wssync.retry`：任一节点非 `ready`（离线/不可达）时，即使本轮是 `partial` 也带新清单重跑
  （此前只有 `failed` 才允许，3 节点场景重试会返回 400）；指定 `node_id` 同样覆盖。
- `l1_agent`：Linux 下 `RLIMIT_CPU`/`RLIMIT_AS` 由内核直接生效，现在把 `SIGXCPU` / `MemoryError`
  翻译成带具体限制值的原因（`worker_cpu_limit: limit=3.00s ... signal=SIGXCPU backend=rlimit`、
  `worker_memory_limit: limit=128MB ... backend=rlimit`），不再只剩 `exit=-24` / `MemoryError`。
- `scripts/node-win.ps1` 新增可选 `-MetricsUdpPort` / `-MetricsUdp`；
  `scripts/node-kali.sh` 新增可选 `CONTROL_METRICS_UDP_PORT` / `AGENT_METRICS_UDP`。
  不传时行为与原来完全一致。另加 `-SingleReplica`（不配 peer，quorum=1）。
- 新增 `scripts/cluster-up.ps1`：一键恢复本机 cluster 运行面（控制面 + Agent + UI 网关，
  带 UDP 指标与端口自检），用于关机/重启后；不注册系统服务、不碰 DSH 客户端。

验证：Kali 真实实例（控制面 19100 + 3 Agent + UI 19150 + UDP 19110）关键路径全跑通，
证据 `docs/evidence/kali-real-20261202/`；阶段二三副本/并发 worktree/dashboard mTLS/mesh IP
证据 `docs/evidence/kali-real-20261202-phase2/`；仓库 46 tests OK、selfcheck 9/9。

## core — 2026-11-30

**worker 进程级隔离（CLUSTER-7）+ 任务级 Git worktree（CLUSTER-8）。**

- 每个任务改为独立 `python -m cluster.worker_runner` 进程；Windows Job Object / Linux rlimit
  内存与 CPU 限额，父进程 0.2s 采样并 kill，`/workers` 暴露 pid/limits/exit_reason。
  `max_workers` 与准入逻辑未改。
- 任务输入带 `workspace_repo` 时，在 `.state/worktrees/<task_id>` 建独立 worktree +
  `task/<task_id>` 分支，worker cwd 指向 worktree；产物落 `<artifact_base>/<task_id>`。
  分支/目录已存在时拒绝覆盖；不自动删除，清理走 `cluster worktree remove`。
- 行为级 Watchdog：CPU 无进展超过阈值 → kill，`POST /control/events` 写入 dispatch_log。
- 控制面 3 副本裸机脚本 `scripts/control-3replicas.ps1`（quorum=2，kill 1 仍认领）。
- MCP Adapter 统一暴露 resources/prompts/sampling；`sampling/createMessage` host 钩子为显式 mock。
- 指标通道分离：控制面 `--metrics-udp-port`，Agent `--metrics-udp` 只发 UDP，不占 `/control/metrics`。

## dsh-cluster-ui 1.2.2 — 2026-11-30

**设置页连接信息可编辑并落盘；工作区冲突可人工裁决，失败项可按节点重试。**

### 变更

- **连接信息可编辑（CLUSTER-3）**：设置页可填写控制面 URL、TLS 目录、证书名，
  「测试连接」只探测，「保存并切换」先请求 `/control/health`，成功后才切换内存中的
  `control`/`TLS`/`Orchestrator` 并写 `.state/ui/connection.json`；失败不切换、不写半成品。
  网关下次启动会读取该文件，命令行默认值被保存值覆盖。
- **工作目录可配置（CLUSTER-3）**：新建工作区可填 win / kali 根目录，透传给
  `POST /api/workspaces` 的 `roots`；留空仍用节点默认根。
- **冲突人工裁决（CLUSTER-4）**：`POST /api/workspace/sync` 支持 `defer_conflicts=true`，
  冲突不再自动覆盖，run 保持 `partial` 并给出“有 N 个冲突待处理”；每个冲突可
  「保留 <node>」或「标记手工合并」，`POST /api/workspace/sync/resolve` 执行并回写状态。
  已自动裁决的旧 run 不允许再选落败方（落败方已被覆盖），会明确报错。
- **按节点重试（CLUSTER-4）**：`POST /api/workspace/sync/retry` 支持 `node_id`，
  只重试该节点相关的失败项；UI 的逐节点表每行带「重试该节点」。

### 验证

- 双机真机（win-node + kali-node）：
  - 连接设置：有效配置 200/18ms；错 URL、缺证书、不可达控制面均 400，当前连接不变；
    保存后重启网关仍读到 `connection.json`（saved=true，saved_at 保留）。
  - 自定义根 `roots-check`：win `S:\cluster\.state\workspaces\roots-check-custom`、
    kali `~/cluster-test/workspaces/roots-check-custom`，3 文件两端一致。
  - 冲突：defer 运行 `sync-4708c34d` 两侧文件都保留；`keep=win-node` 后 kali 变 `win-version`；
    `keep=manual` 后两侧仍不同但冲突标记 resolved。
  - 单节点重试：kali 上 `blocked5.txt` 是目录，run `sync-3ba6ce56` partial（2 个 write@kali-node 失败）；
    删目录后 `retry {node_id:kali-node}` → attempt 2、done、failed 0、kali written 2。
- 仓库测试 46 OK；selfcheck 9/9；UI 回归 26/26；响应式 12/12。

### 已知限制

- 连接切换是网关进程内热切；若控制面/证书文件后来被删除，重启网关会回退到命令行参数。
- 冲突裁决没有三方合并；`manual` 只标记，不生成合并结果。
- 按节点重试只覆盖逐文件失败项；节点级“整轮失败”仍会重跑整轮（新 run，parent_run 指向旧 run）。

## dsh-cluster-ui 1.2.1 — 2026-11-30

**主机区新增「卡片 / 表格」双视图；工作区同步补上节点级失败的重试与离线节点显式标记。**

### 变更

- **主机表视图（CLUSTER-1 验收的表格形态）**：节点区右上角切「卡片 / 表格」。
  表格按验收字段排列：主机、状态、OS、mesh IP、CPU、内存、网络、worker、能力数、agents；
  点击一行展开该主机的 agent 表（cap_id、kind、运行状态、当前任务、说明）。
  字段缺失一律显示 `—`，不用 0 冒充；表格只读，不新增任何写接口。
  切到表格时右侧任务/同步栏下沉为两列，表格占满内容区，避免 10 列被窄栏截断。
- **离线节点写入同步结果**：`wssync` 现在把控制面已知但离线的节点也写进
  `run.nodes`（status=unreachable + “节点离线，未参与本轮同步”），不再只列在线节点。
- **节点级失败可重试**：当一轮同步因“可用节点不足”失败、没有逐文件失败项时，
  `POST /workspace/sync/retry` 会带新清单重跑一轮，新 run 的 `parent_run` 指向旧 run；
  面板以服务端返回的新 run id 为准。节点恢复后可直接从同步页重试。
- **Agent 侧日志补齐**：`/invoke` 与 worker 任务执行现在会各打一行
  （cap_id / task_id / worker / 耗时 / 错误），目标节点日志可独立核对任务分派结果。

### 验证

- 双机真机（Windows win-node + Kali kali-node，同一控制面）：
  - 主机表 2 行 × 10 列，kali 行展开 6 个 agent；win CPU 17% / 内存 83% / worker 0/4 / 能力 6，
    kali 0% / 10% / 0/4 / 6。同刻 JSON 与表格快照在 `docs/evidence/cluster-1/20261130T031405Z/`。
  - Router 对话框走 L2 跑 `skill:kalisys@1.0.0` → `t-22a0b74d @ kali-node 20.3ms`；
    控制面与 kali 节点日志同 task id；断开 kali 后同一指令返回 `unreachable`。
  - 工作区 `verify-1130`：创建后首轮复制 3 个文件；注入冲突后 `newest` 由 kali 胜出并写回 win；
    停掉 kali 的一轮 `failed`（kali=unreachable），恢复后重试生成 `sync-e9780342`（parent=旧 run）→ `done`，4 文件一致。
- 仓库测试：`python -m unittest discover -s tests` → **46 tests OK**；
  `python -m cluster selfcheck` → **9/9 通过**。

### 已知限制

- 表格视图在 <920px 宽度下横向滚动；这是 10 列验收字段的取舍。
- 冲突处理仍是 `newest` / `prefer:<node>` 自动裁决，没有逐文件手工选择/三方合并。
- 重试是“整轮重跑”，没有单节点/单文件粒度；单节点重试仍待做。

## dsh-cluster-ui 1.2.0 — 2026-11-26

**首屏结构性重做：从「一叠等权卡片」改为「状态带 + 指标条 + 工作台」三段式。
纯前端改动，接口、路由与交互入口零变更。**

上一版（1.1.1）把字号、留白、配色整理了一遍，但整体仍是"一叠等宽白卡自上而下"：
每块权重相同，读起来没有入口，也没法一眼看出集群现在到底好不好。
这一版换的是结构，不是皮肤。设计来源与取舍见 `docs/design/cluster-ui.md`。

### 变更

- **新增「集群实时状态」带（本页视觉重心）**：一句话结论（`集群运行正常` /
  `N 台节点离线` / `集群在线 · N 台节点高负载` / `集群在线 · 采样已过期`），
  左侧色条按严重度变色，右侧逐节点列出状态与当前 CPU。
  这是"一眼看出当前状态"的落点，不再需要用户去读小字。
- **状态判定收敛到单一函数 `nodeCondition()`**，卡片与状态带共用。
  修掉旧版两处各写一套导致的自相矛盾（标题说高负载、卡片说在线）。
  新增「能力异常」一档；`alive:false` 优先级最高。
- **异常必须带原因**：卡片右上角直接写 `CPU 91% · 内存 86%`、`采样停在 9s 前`、
  `2 个能力不可用`。只给红点等于让用户自己去猜。
- **节点卡接入 3px 顶部状态条 + 状态胶囊 + 稳定最小高度**，同排卡片底边对齐。
  （实现上修正了一个真实缺陷：CSS 写在 `.dcu-host-card`，而 JSX 仍输出 `.dcu-card`，
  这 8 个 class 当时是空转的，等于卡片体系完全没生效。）
- **工作台改为「主列 + 窄栏」两栏**：主列是节点运行状况，窄栏固定放任务队列与同步状态。
  次要但需要常看的信息不再和主内容抢整行。
- **每个指标固定色相**（CPU 恒蓝、内存恒紫），高负载**只把数值标红**、不染整条。
  旧版把超 90% 的条整根染红，同一张图里冒出第三种颜色，读不出它属于哪根指标。
- **Router 从内容流中的卡片改为贴底常驻栏**：`flex` 最后一项，不覆盖内容区
  （实测 `.dcu-body` 底边 ≤ Router 顶边）；展开时最多 42vh，日志区内部滚动，
  输入框与提示行不再被挤出视口。深棕渐变改为与状态带同源的深蓝命令色。
- 品牌标记、标题栏与标签页对齐 Tabler 的 `page-header` 分段；内容区设 1600px 上限。
- 事件状态文案校正：「失败」→「历史失败」（累计值，不能读成当前故障），
  「最近同步」→「最近完成的同步」。

### 未变（刻意保持）

- `/cluster-ui/api/*` 全部接口、Router 路由、host 侧代理与鉴权：**零改动**。
- 所有面板、标签页、折叠、按钮、表单入口、设置页功能：数量与行为不变。
- 不引入任何依赖；仍无构建步骤，`lib/client.js` 依旧是可直接加载的 bundle。

### 验证

- **交互回归** `scripts/ui-preview/check.mjs`：after **26/26**、baseline **23/26**。
  前 22 条是冒烟断言（两侧都绿 = 行为没变）；新增 3 条本版专属断言在 baseline 上
  必然失败，因此确有判别力：
  - 状态带存在，且与节点卡对同一台机给出同一句话（baseline 两边都不存在）
  - 工作台为「主列 + 窄栏」两栏布局（baseline 无 `.dcu-workbench`）
  - Router 为贴底常驻栏且不覆盖内容区（baseline 实测 routerBottom=137 / viewportH=904）
- **响应式** `scripts/ui-preview/responsive.mjs`：12 档宽度（1600 → 360）**无横向溢出**；
  断点为 5 列（≥1100）→ 3 列（900–1100）→ 2 列（≤900），工作台在 ≤900 折为单列。
- **状态逻辑** 7/7：采样 30 秒阈值、90% 高负载阈值、离线优先、degraded 分支、
  两处共用同一判定、NODE_TEXT 覆盖五态、异常带原因。
- **仓库测试**：`python -m unittest discover -s tests` → **46 tests OK**；
  `python -m cluster selfcheck` → **9/9 通过**。
- **对比截图**（同场景 / 同视口 1440×1000 / 同主题 / 同一份 fixture / 冻结时钟
  `1795000000000`）：`docs/evidence/ui-1.2.0/compare/`，基线提交 `751ea01`
  写死在 `scripts/ui-preview/server.mjs` 的 `BASELINE_REV`。
- **证据链**：每张 PNG 带 sha256 与浏览器侧证据块（真实加载的脚本 URL、
  注入样式表哈希是否等于当前 bundle 的 CSS 段、CSS 选择器空转数、根元素计算色）。
  这层是必要的——本版就出现过"改了一堆 CSS 但选择器不匹配、图上毫无变化"的情况。

### 已知限制

- 截图来自 `scripts/ui-preview` 的独立预览环境（真实 `client.js` + 真实 React 18 UMD +
  从本机 DSH 主题包抽取的 token + 与网关同形状的 fixture），**不是 3080 上的实例**
  （3080 不重启）。因此未覆盖：DSH 主面板外层容器的实际宽度约束、皮肤插件对
  `.dcu-*` 的覆盖、真实数据极端形态（超长节点名、0 工作区、全部离线）。
- 面板自建局部配色，与皮肤插件（如 dream skin）的调色板不再完全同源；
  若皮肤整体换色，需要一起复核。
- 图表仍是静态 SVG/CSS，节点数量增长时的渲染性能未压测。
- 预览环境的一次性准备需 `npm pack react@18.3.1 react-dom@18.3.1`（联网），
  产物在 `.cache/ui-harness/`（已 gitignore），换机需重跑。

## dsh-cluster-ui 1.1.1 — 2026-11-24

**面板视觉重做第二版：信息层级、留白、字号与图表观感。纯前端改动，接口与交互零变更。**

第一版（1.1.0）用纯 SVG/CSS 搭出了「总览行 + 图表 + 节点卡」，但读起来仍然是「一串
同样轻重的灰字 + 一叠等权卡片」：健康总览是 13px 数字与 11px 标签平铺在一行，
卡片靠 0.5px 细线与页面同色，标题、说明、表格几乎同一档字号，整屏没有重心。

### 变更

- **健康总览改成「五格数据条」**：小标签（11.5px，字重 650）在上，数值 30px 在下，
  注解退到 12px 次要色。数值自成一个视觉锚点，扫读时先看到「2/2、2/2、1、完成、
  42ms」，再看注解。Quorum 由 `2 · 2 副本` 改为 `2/2`（几选几一眼可读）。
- **建立面板自己的局部 token**（`--dcu-page` / `--dcu-surface` / `--dcu-line` /
  `--dcu-elev`）。原先直接用主题的 `bg-layer-1/2/3`，而浅色主题把这四层全映射到
  同一个 `#fff`，卡片和页面同色，只能靠 0.5px 细线分家。现在页面用 `bluish-50`
  托底、白卡浮在上面带一层柔和投影；暗色沿用主题的 `#151517` / `#232324` 层次。
  ⚠️ 这组 token 同时定义在 `.dcu-root` 与 `.dcu-settings` 上，**且两处都真的把它
  用在 `background` 上** —— 设置页不是主面板的后代节点，只定义变量而不消费，
  设置页的底色仍是透明的、透出 host 的白色，卡片与页面又变回同色。
- **字号与留白整体抬一档**：标题 15→24px、图表标题 12.5→15px、条形数值 11→13px、
  卡片内边距 11×14→18×22px、模块间距 12→20px。内容区宽度上限 1480px 并居中，
  超宽屏下不再把一行文字拉到 2400px 行长。
- **条形图加粗、趋势图加高**：CPU/内存轨道 8→10px，趋势图 30→40px，折线 1.4→1.6。
  轨道改用半透明灰而不是主题 `bg-layer-3`——皮肤插件会把那层压到与卡片同色，
  轨道看不见时「0%」与「没有数据」就分不出来。
- **分区标题**：节点区上方加「标题 + 延伸细线」，把总览数字与逐节点明细切成两段。
- **明细里 22 处内联 fontSize 收敛成 `.dcu-cap` / `.dcu-cap-lg`**：内联会盖掉整体
  排版比例，同一层级的说明文字原本散成 11 / 11.5 / 12 三种。
- **修掉四个布局缺陷**（前两个是既有问题，后两个是本次过程中引入并随即修掉的）：
  - Router 深色条被 flex 压缩到比自己的 header 还矮，右下按钮戳出卡片
    （实测按钮下边界比卡片下边界多出 6px）。给固定高度区块加 `flex: none`。
  - 节点卡栅格默认 `stretch`，没展开明细的卡被拉到与展开的一样高，右侧一片空白。
    改 `align-items: start`。
  - 健康总览的换行实现：flex-wrap 会把末行不足一行的格拉满（719px 下末格 682px，
    是其它格的两倍），且行与行之间没有横线。改为**按断点写死列数的 grid**，
    格线全部由单元格 border 提供、边缘重复线靠 `margin` + `overflow:hidden` 裁掉。
  - `.dcu-cards` 的 `minmax(360px,1fr)` 在 375px 视口下撑出横向滚动条
    （卡片 360 宽 > 可用 339），改用 `minmax(min(360px,100%),1fr)` 夹住。
- **`.dcu-error` 不再在 Router 深色板上打白底**：错误块只在浅色面板（`.dcu-overview`
  / `.dcu-run` / `.dcu-settings`）里用卡面色，Router 作用域内换成半透明红。
- **窄屏头部**：副标题允许收缩省略、刷新按钮 `white-space:nowrap`，不再被压成「刷/新」两行。
- **`prefers-reduced-motion` 覆盖全部 6 处过渡**（原先只守卫了两条进度条）。

### 未变（刻意保持）

- `/cluster-ui/api/*` 全部接口、Router 相关路由、host 侧代理与鉴权：**零改动**。
- 所有面板、标签页、折叠、按钮、表单入口：数量与行为不变（见下「验证」）。
- 不引入任何依赖，仍然没有构建步骤，`lib/client.js` 依旧是可直接加载的 bundle。

### 验证

- **交互回归** `scripts/ui-preview/check.mjs`：after **24/24**、baseline **21/24**。
  前 20 条是冒烟断言，两侧都绿 = 行为没变；后 4 条是本版专属（统计格两行/留白/
  设置页 token 被消费/路由 200 且字段齐全），只在 after 成立 —— 这组断言确实有判别力，
  不是"两侧同绿就宣布通过"。
- **定点复验** `scripts/ui-preview/verify-fixes.mjs`：**13/13**，逐条实测
  设置页底色 ≠ 卡片色、Router 错误块非白底、360/375/390/414 无横向溢出、
  1440/1100/719 三档每行格宽严格相等且行间有横线。
- **响应式** `scripts/ui-preview/responsive.mjs`：12 档宽度（1600 → 360）**无横向溢出**
  （基线同样 12/12 —— 溢出不是本次修的唯一指标，换行正确性由上面那组断言覆盖）。
- **仓库测试**：`python -m unittest discover -s tests` → **46 tests OK**；
  `python -m cluster selfcheck` → **9/9 通过**。
- **对比截图**（同场景 / 同视口 1440×1000 / 同主题 / 同一份 fixture / 冻结时钟
  `1795000000000`）：`docs/evidence/ui-1.1.0/compare/`。基线提交 `fc5ac39`
  写死在 `scripts/ui-preview/server.mjs` 的 `BASELINE_REV` 里（不用 `HEAD`，
  否则服务在改动后启动会把"改前"取成"改后"）；对比图副标题印的是
  baseline/after/tokens/fixtures 四份 sha256，可独立复核。

### 已知限制

- 截图来自 `scripts/ui-preview` 的独立预览环境（真实 `client.js` + 真实 React 18 UMD +
  从本机 DSH 主题包抽取的 token + 与网关同形状的 fixture），**不是 3080 上的实例**
  （3080 不重启）。因此没有覆盖：DSH 主面板外层容器的实际宽度约束、皮肤插件对
  `.dcu-*` 的覆盖，以及真实数据的极端形态（超长节点名、0 工作区等）。
- 面板自建了一套局部配色，与皮肤插件（如 dream skin）的调色板不再完全同源；
  若皮肤整体换色，面板的页面底色与投影需要一起复核。
- 图表仍是静态 SVG/CSS，节点数量增长时的渲染性能未压测。
- 预览环境的一次性准备需要 `npm pack react@18.3.1 react-dom@18.3.1`（联网），
  解包产物在 `.cache/ui-harness/`（已 gitignore），换机需重跑一遍。

## Unreleased（2026-11-20）— Notice

**README 标注「暂时不能使用」。** 仓库根 `README.md` 与 `dsh-plugin/README.md` 顶部已加警告块，
原因：项目仍在开发中，DSH 插件、Router 会话与工作区同步的接口/配置仍在快速变动，可能无通知变更。
本次只改文档，不动代码；不新建 tag，不改 Release。

## v1.0.0 — 2026-11-20

**首个公开版本：core 与 `dsh-cluster-ui 1.0.0` 一并首发。**

仓库此前没有 tag / Release，因此按"首次发布"处理，仓库版本号从 `v1.0.0` 起算
（而不是用 `v1.1.0` 表示"加入 DSH 插件"）。

### 新增

- **DSH 前端插件 `dsh-cluster-ui 1.0.0`**（`dsh-plugin/`），四个落点：
  - 设置页「Cluster」：工作区列表 + 新建工作区（创建即触发全节点同步）
  - 侧边栏 / 主面板「Cluster」：主机卡片（CPU/内存/网络/worker/mesh IP）+ 展开看 agents，5 秒刷新
  - 主面板顶部 Router 对话框：深色板 + 琥珀描边，消息按规则真实下发并逐节点回显
  - 工作区同步页：逐节点/逐文件结果、冲突双 sha256、失败重试
- **L6 工作区同步**：`cluster/wssync.py`（清单比对 / `newest` 与 `prefer:<node>` 冲突裁决 / 只搬差异 / 逐项重试）
  + 节点侧执行器 `skill:ws@1.0.0`（`examples/plugins/skills/ws/`，manifest/read/write/stat，realpath 防穿越）。
- **L6 UI 网关**：`cluster/ui_api.py` + `python -m cluster ui`，回环 HTTP + Bearer token，把控制面/节点包成 `/api/*`；
  浏览器不直连，token 与 mTLS 证书都留在服务端。
- Windows 后台启动支持 `cluster/winproc.py`（隐藏控制台窗口）。

### 兼容性

- DSH `0.2.1-rc.2` 实测（插件声明 `engines.dsh >= 0.2.1-alpha.2`）；Node `^22.19.0 || >=24`。
- Python ≥ 3.10，纯标准库；mTLS 需要 `openssl` 可执行文件。

### 已知限制

- Router 是**规则路由器**，不是 LLM；认不出的文本明确回「没看懂」+ 指令表。
- 工作区同步只覆盖新增/更新，**不传播删除**；无三方合并；单文件读上限 2MB，单节点清单上限 5000 个文件。
- Windows 非管理员不能建 TUN：no-tun 节点到不了 mesh 网段，`[[peer]]` 必须写 underlay IP，且加 `port_forward` 会让 `easytier-core` 退出。
- 网络指标单位随平台（Windows `packets/s`，Linux `bytes/s`），面板不换算。
- worker 是线程级隔离，不是容器。
