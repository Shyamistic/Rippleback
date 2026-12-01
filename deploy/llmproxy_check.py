"""Docker acceptance for the LLM proxy (W18).

Run `python deploy/llmproxy_check.py [--minimal] [--keep]`.

Brings up the dev stack plus deploy/compose.llmproxy.yaml under one compose project and checks the
boundary the plan promises:

1. an agent container's environment holds no provider key;
2. a direct call from the agent container to the Bedrock endpoint fails;
3. the agent cannot reach the provider address either (only the proxy can);
4. the proxy container holds the key and reaches its configured provider, which here is the fake
   provider's address (no AWS account, nothing billed);
5. a request from the agent, with its own task token, goes agent -> proxy -> provider and comes back
   with the provider's answer, and the provider saw the right credential;
6. with the cap at 0 the same request gets a plain limit_reached.

`--minimal` starts only the agent, the proxy and the fake provider (`up --no-deps`), which is what
the checks need, and skips the services that take long to build (gateway, store, bank, ops). The
gateway is then checked from the merged compose configuration, not its running environment.

It prints one line per check and exits 1 if any fails. Nothing here calls a paid API. Settings come
from the environment with the defaults of run R3a (project rb-r3a, ports 18530-18539);
RB_CHECK_PROJECT and RB_CHECK_PORT_BASE change them.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.gateway.sources import IdSource, SystemClock
from rippleback.gateway.tokens import TokenService
from rippleback.llmproxy import public_key_b64

ROOT = Path(__file__).resolve().parents[1]
PROJECT = os.environ.get("RB_CHECK_PROJECT", "rb-r3a")
PORT_BASE = int(os.environ.get("RB_CHECK_PORT_BASE", "18530"))
PREFIX = PROJECT
FILES = ["-f", "deploy/compose.yaml", "-f", "deploy/compose.llmproxy.yaml"]
BEDROCK_HOST = "bedrock-runtime.us-east-1.amazonaws.com"
GATEWAY_ID = "rb-gw-dev-1"
results: list[tuple[str, bool, str]] = []


def run(
    args: list[str], env: dict[str, str], timeout: int = 900
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout, check=False
    )


def compose(
    env: dict[str, str], *args: str, timeout: int = 900
) -> subprocess.CompletedProcess[str]:
    return run(["docker", "compose", "-p", PROJECT, *FILES, *args], env, timeout)


def inside(env: dict[str, str], container: str, code: str) -> subprocess.CompletedProcess[str]:
    return run(["docker", "exec", f"{PREFIX}-{container}", "python", "-c", code], env, 60)


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""), flush=True)


def stack_env(secret: str, public: str, cap: str, admin: str) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "RB_CONTAINER_PREFIX": PREFIX,
            "RB_PG_PASSWORD": secrets.token_hex(8),
            "RB_GATEWAY_PORT": str(PORT_BASE + 1),
            "RB_BANK_PORT": str(PORT_BASE + 2),
            "RB_MAILPIT_SMTP_PORT": str(PORT_BASE + 3),
            "RB_MAILPIT_API_PORT": str(PORT_BASE + 4),
            "RB_LLMPROXY_PORT": str(PORT_BASE + 0),
            "RB_LLM_API_KEY": secret,
            "RB_LLM_PROVIDER": "bedrock",
            "RB_GLOBAL_LLM_SPEND_CAP": cap,
            "RB_TOKEN_PUBLIC_KEY": public,
            "RB_LLMPROXY_ADMIN_TOKEN": admin,
        }
    )
    env.pop("RB_LLM_BEDROCK_ENDPOINT", None)
    return env


def chat_from_agent(env: dict[str, str], token: str, text: str) -> tuple[int, str]:
    code = (
        "import json, os, urllib.request, urllib.error\n"
        "req = urllib.request.Request(os.environ['RB_LLMPROXY_URL'] + '/v1/chat/completions',\n"
        f"  data=json.dumps({{'messages': [{{'role': 'user', 'content': {text!r}}}]}}).encode(),\n"
        f"  headers={{'authorization': 'Bearer {token}', 'content-type': 'application/json'}})\n"
        "try:\n"
        "    r = urllib.request.urlopen(req, timeout=20)\n"
        "    print(r.status); print(r.read().decode())\n"
        "except urllib.error.HTTPError as e:\n"
        "    print(e.code); print(e.read().decode())\n"
    )
    out = inside(env, "agent", code)
    status, _, body = out.stdout.partition("\n")
    return int(status or 0), body


def main() -> int:
    keep = "--keep" in sys.argv
    minimal = "--minimal" in sys.argv
    signing = Ed25519PrivateKey.generate()
    seed = base64.b64encode(signing.private_bytes_raw()).decode("ascii")
    public = public_key_b64(seed)
    secret = "rehearsal-provider-key-" + secrets.token_hex(12)
    admin = secrets.token_hex(12)
    tokens = TokenService(
        audience=GATEWAY_ID, signing_key=signing, clock=SystemClock(), ids=IdSource("check")
    )
    token = tokens.issue("matcher", "matcher", task_id="task-check-1").token
    env = stack_env(secret, public, "100", admin)
    try:
        services = ["--no-deps", "agent", "llmproxy", "fake-provider"] if minimal else []
        up = compose(env, "up", "-d", "--build", "--wait", "--wait-timeout", "600", *services)
        what = "agent, llmproxy, fake-provider" if minimal else "dev stack plus llmproxy"
        check(f"stack up ({what})", up.returncode == 0, up.stderr.strip()[-300:])
        if up.returncode != 0:
            return 1
        agent_env = run(["docker", "exec", f"{PREFIX}-agent", "env"], env, 30).stdout
        check(
            "agent environment holds no provider key",
            secret not in agent_env and "RB_LLM_API_KEY" not in agent_env,
            "agent env names: "
            + ",".join(sorted(line.split("=")[0] for line in agent_env.split())),
        )
        config = json.loads(compose(env, "config", "--format", "json").stdout)
        holders = sorted(
            name
            for name, svc in config["services"].items()
            if "RB_LLM_API_KEY" in (svc.get("environment") or {})
        )
        check(
            "only the llmproxy service is given RB_LLM_API_KEY",
            holders == ["llmproxy"],
            str(holders),
        )
        if not minimal:
            gateway_env = run(["docker", "exec", f"{PREFIX}-gateway", "env"], env, 30).stdout
            check(
                "gateway environment holds no provider key",
                secret not in gateway_env and "RB_LLM_API_KEY" not in gateway_env,
            )
        direct = inside(
            env,
            "agent",
            f"import socket; socket.create_connection(('{BEDROCK_HOST}', 443), 5)",
        )
        check(
            "agent -> Bedrock endpoint directly fails",
            direct.returncode != 0,
            direct.stderr.strip().splitlines()[-1] if direct.stderr.strip() else "",
        )
        sideways = inside(
            env, "agent", "import socket; socket.create_connection(('fake-provider', 8080), 5)"
        )
        check("agent -> provider address directly fails", sideways.returncode != 0)
        proxy_has_key = inside(
            env, "llmproxy", "import os; print(os.environ.get('RB_LLM_API_KEY', ''))"
        )
        check("proxy container holds the key", proxy_has_key.stdout.strip() == secret)
        reach = inside(
            env, "llmproxy", "import socket; socket.create_connection(('fake-provider', 8080), 5)"
        )
        check("proxy -> configured provider (fake-provider:8080) reachable", reach.returncode == 0)
        status, body = chat_from_agent(env, token, "say hello from the agent")
        answer = json.loads(body) if status == 200 else {}
        content = answer.get("choices", [{}])[0].get("message", {}).get("content", "")
        check(
            "agent -> proxy -> provider answers",
            status == 200 and content.startswith("fake-reply:"),
            f"HTTP {status}",
        )
        stats = inside(
            env,
            "llmproxy",
            "import urllib.request; print(urllib.request.urlopen('http://fake-provider:8080/_stats').read().decode())",
        )
        seen = json.loads(stats.stdout or "{}")
        check(
            "provider saw the proxy's credential and no other",
            seen.get("authorized", 0) >= 1 and seen.get("unauthorized", 1) == 0,
            json.dumps(seen),
        )
        print("--- cap 0 ---", flush=True)
        env["RB_GLOBAL_LLM_SPEND_CAP"] = "0"
        redo = compose(env, "up", "-d", "--no-deps", "--force-recreate", "--wait", "llmproxy")
        check("proxy restarted with the cap at 0", redo.returncode == 0, redo.stderr.strip()[-200:])
        # A different request: the cache would otherwise replay the first answer at cap 0.
        status, body = chat_from_agent(env, token, "a request the cache has never seen")
        error = json.loads(body).get("error", {}) if body else {}
        check(
            "cap 0 gives a plain limit_reached",
            status == 402 and error.get("code") == "limit_reached",
            error.get("message", ""),
        )
    finally:
        if not keep:
            down = compose(env, "down", "-v", "--remove-orphans", timeout=300)
            print(f"compose down: exit {down.returncode}", flush=True)
    failed = [name for name, ok, _ in results if not ok]
    print(f"{len(results) - len(failed)} of {len(results)} checks passed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
