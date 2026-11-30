# CLUSTER-11 MCP 全能力验收（2026-11-30）

## 实现

- `McpAdapter` 初始化声明 `tools/resources/prompts/sampling` 四类能力；每个 MCP server 在
  能力表里多出 3 个网关能力：
  - `mcp:<name>/resources@ver`（`op=list|read`）
  - `mcp:<name>/prompts@ver`（`op=list|get`）
  - `mcp:<name>/sampling@ver`
- `resources/list|read`、`prompts/list|get` 走同一 JSON-RPC stdio 连接。
- sampling 是 **server → client** 请求：reader 线程识别 `sampling/createMessage` 并回
  `sampling/createMessage` response；当前 host 钩子是显式 mock（`cluster-mock-sampling: ...`），
  不是假装有真实模型。生产可在 plugin spec `sampling.response` / handler 接入真实模型。
- 不支持的 op 显式失败，不静默降级。

## 实测（mcpfull-node 17600，经 L2 `run`）

| 能力 | 结果 | 证据 |
|---|---|---|
| `mcp:full/resources@1.0.0 {"op":"list"}` | done，返回 `test://hello` | `cl11-resources-list.json` |
| `{"op":"read","uri":"test://hello"}` | done，返回 `hello resource` | `cl11-resources-read.json` |
| `mcp:full/prompts@1.0.0 {"op":"get","name":"greet"...}` | done，返回 `Hello cluster` | `cl11-prompts-get.json` |
| `mcp:full/sampling@1.0.0 {"text":"hello-sampling"}` | done，返回 `sampled: cluster-mock-sampling: hello-sampling` | `cl11-sampling.json` |
| `{"op":"write"}` | failed，`resources op 只支持 list/read: write` | `cl11-unsupported.json` |
| 能力注册表 | 5 条 `mcp:full/*`（echo/sample/resources/prompts/sampling） | `cl11-caps.json` |

测试 server/plugin 原文：`mcp_full_server.py`、`full.yaml`。

## 限制

- sampling 的 host 是显式 mock；没有接入真实 LLM 采样。若需要真实采样，应替换
  `McpAdapter._sample` 或 plugin spec 的 `sampling.handler`，并把 model/usage 写回审计。
- 只测 stdio MCP；HTTP/SSE transport 未接。
- resources/prompts 作为**网关能力**暴露（每类一个 cap），不是每个 resource/prompt 单独一个 cap；
  UI/调度按 `op` 参数选择具体条目。
- 只测 Windows；MCP server 是示例实现。