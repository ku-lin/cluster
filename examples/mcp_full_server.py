"""MCP full-capability test server: tools + resources + prompts + sampling.

stdio line-delimited JSON-RPC 2.0. `sample` tool sends a `sampling/createMessage`
request back to the client and waits for the response before returning the tool result.
"""

from __future__ import annotations

import json
import sys

TOOLS = [
    {"name": "echo", "description": "echo text", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
    {"name": "sample", "description": "ask client host to sample a message", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
]
RESOURCES = [{"uri": "test://hello", "name": "hello", "mimeType": "text/plain", "description": "hello resource"}]
PROMPTS = [{"name": "greet", "description": "greeting prompt", "arguments": [{"name": "who", "required": True}]}]

pending_sample = None


def send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(req: dict) -> None:
    global pending_sample
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": params.get("protocolVersion", "2024-11-05"),
            "capabilities": {"tools": {}, "resources": {}, "prompts": {}, "sampling": {}},
            "serverInfo": {"name": "mcp-full-test", "version": "1.0.0"},
        }})
        return
    if method == "notifications/initialized":
        return
    if method == "tools/list":
        send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        return
    if method == "resources/list":
        send({"jsonrpc": "2.0", "id": req_id, "result": {"resources": RESOURCES}})
        return
    if method == "resources/read":
        uri = params.get("uri")
        send({"jsonrpc": "2.0", "id": req_id, "result": {"contents": [{"uri": uri, "mimeType": "text/plain", "text": "hello resource"}]}})
        return
    if method == "prompts/list":
        send({"jsonrpc": "2.0", "id": req_id, "result": {"prompts": PROMPTS}})
        return
    if method == "prompts/get":
        who = (params.get("arguments") or {}).get("who", "world")
        send({"jsonrpc": "2.0", "id": req_id, "result": {
            "description": "greeting prompt",
            "messages": [{"role": "user", "content": {"type": "text", "text": f"Hello {who}"}}],
        }})
        return
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "echo":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": str(args.get("text", ""))}], "isError": False}})
            return
        if name == "sample":
            pending_sample = {"id": req_id, "text": str(args.get("text", ""))}
            send({"jsonrpc": "2.0", "id": "sample-1", "method": "sampling/createMessage", "params": {
                "messages": [{"role": "user", "content": {"type": "text", "text": str(args.get("text", ""))}}],
                "maxTokens": 64,
            }})
            return
        send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"unknown tool {name}"}})
        return
    if req_id is not None:
        send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"unknown method {method}"}})


def main() -> int:
    global pending_sample
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if pending_sample is not None and "method" not in req and req.get("id") == "sample-1":
            text = ""
            result = req.get("result") or {}
            content = result.get("content") if isinstance(result, dict) else None
            if isinstance(content, dict):
                text = str(content.get("text") or "")
            send({"jsonrpc": "2.0", "id": pending_sample["id"], "result": {
                "content": [{"type": "text", "text": f"sampled: {text}"}], "isError": False,
            }})
            pending_sample = None
            continue
        handle(req)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())