"""验收用 Skill：睡指定秒数后回一行 JSON。

输入：{"seconds": 25, "echo": "任意标签"}
输出：{"slept": 25.0, "host": "<hostname>", "echo": "...", "finished_at": <unix ts>}
"""

import json
import platform
import socket
import sys
import time


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        payload = {}
    try:
        seconds = float(payload.get("seconds", 5))
    except (TypeError, ValueError):
        seconds = 5.0
    seconds = max(0.0, min(seconds, 600.0))
    started = time.time()
    time.sleep(seconds)
    print(json.dumps({
        "slept": round(time.time() - started, 2),
        "requested": seconds,
        "host": socket.gethostname(),
        "platform": platform.system(),
        "echo": payload.get("echo"),
        "finished_at": time.time(),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())