"""A small control-API client, meant to run inside the gateway container.

    docker exec <gateway> python -m rippleback.gateway.ctl token <agent_id> <role>
    docker exec <gateway> python -m rippleback.gateway.ctl get /health
    docker exec <gateway> python -m rippleback.gateway.ctl post /sealed-tasks '{"prompt": "..."}'

The container already holds `RB_CONTROL_TOKEN` and reaches its own control listener, so an operator
or the harness can mint an agent token without the control credential leaving the container. The
output is the token, or the JSON the API answered.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any


def _base() -> str:
    host = os.environ.get("RB_CONTROL_HOST", "127.0.0.1")
    port = os.environ.get("RB_CONTROL_PORT", "8081")
    return os.environ.get("RB_CONTROL_URL", f"http://{host}:{port}") + "/control/v1"


def call(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        _base() + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {os.environ['RB_CONTROL_TOKEN']}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            answer: dict[str, Any] = json.load(response)
            return answer
    except urllib.error.HTTPError as error:
        sys.exit(f"{method} {path}: HTTP {error.code}: {error.read().decode()[:300]}")


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "token":
        print(call("POST", "/tokens", {"agent_id": argv[1], "role": argv[2]})["token"])
    elif len(argv) == 2 and argv[0] == "get":
        print(json.dumps(call("GET", argv[1])))
    elif len(argv) == 3 and argv[0] == "post":
        print(json.dumps(call("POST", argv[1], json.loads(argv[2]))))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
