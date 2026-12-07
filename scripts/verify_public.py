"""Pull a receipt bundle from the public Rippleback endpoint and check it on your own machine.

    python scripts/verify_public.py                       # newest incident that has a receipt
    python scripts/verify_public.py --incident rollback-vendor-master-2
    python scripts/verify_public.py --url https://.../mcp --out my-bundle

It calls the read-only tools `list_incidents` and `verify_receipt` (with `include_bundle`, OPS-26),
saves the bundle the server checked as `bundle.zip`, and runs `rb-verify` on it here. The exit
status is rb-verify's: 0 means every check passed on your machine, not only on the server.

You need `pip install mcp` and `rb-verify` (`pip install ./verify` from the repository, or the
`rb-verify` of `.\\make.ps1 setup`). Set RB_VERIFY_BIN to the rb-verify executable if it is not on
the path. The public key arrives with the bundle from the same server, so this proves the bundle is
internally consistent and signed by the key it carries; it does not prove who holds that key.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from mcp import Client

DEFAULT_URL = "https://rippleback-35-154-156-136.sslip.io/mcp"


def structured(result: Any) -> dict[str, Any]:  # noqa: ANN401
    content = result.structured_content
    if isinstance(content, dict):
        return content
    return dict(json.loads(result.content[0].text))


def verifier_command() -> list[str]:
    configured = os.environ.get("RB_VERIFY_BIN", "").strip()
    if configured:
        return [configured]
    found = shutil.which("rb-verify")
    if found:
        return [found]
    return [sys.executable, "-m", "rb_verify.cli"]


async def fetch(url: str, incident: str | None) -> tuple[str, dict[str, Any], dict[str, Any]]:
    async with Client(url) as client:
        health = structured(await client.call_tool("get_system_health", {}))
        print(
            "endpoint backend:",
            health.get("backend"),
            "ledger head:",
            health["ledger"]["head_seq"],
        )
        if incident:
            candidates = [incident]
        else:
            listing = structured(await client.call_tool("list_incidents", {}))
            items = listing.get("items") or listing.get("incidents") or []
            candidates = [str(i.get("incident_id") or i.get("id")) for i in reversed(items)]
        if not candidates:
            raise SystemExit(
                "No incident exists yet. Run the loop in docs/CONNECT.md section 6 "
                "(inject a fault, "
                "quarantine, rollback_agent, approve_repair, execute_repair), then run this again."
            )
        for candidate in candidates:
            reply = await client.call_tool(
                "verify_receipt", {"incident_id": candidate, "include_bundle": True}
            )
            if reply.is_error:
                continue
            report = structured(reply)
            if isinstance(report.get("bundle"), dict):
                return candidate, report, report["bundle"]
        raise SystemExit(
            "No incident with a receipt and a bundle was found (the server may predate "
            "include_bundle, OPS-26). Finish a repair first, with execute_repair."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--incident", default=None)
    parser.add_argument("--out", type=Path, default=Path("verify-public-out"))
    args = parser.parse_args()
    incident, server_report, bundle = asyncio.run(fetch(args.url, args.incident))
    args.out.mkdir(parents=True, exist_ok=True)
    archive = args.out / "bundle.zip"
    archive.write_bytes(base64.b64decode(str(bundle["bundle_zip_b64"])))
    print(
        f"incident {incident}: server verdict {server_report.get('verdict')};",
        f"bundle saved to {archive}",
    )
    command = [
        *verifier_command(),
        str(archive),
        "--pubkey",
        str(bundle["public_key"]),
        "--witness-pubkey",
        str(bundle["witness_public_key"]),
        "--json",
        str(args.out / "report.json"),
    ]
    if bundle.get("has_twin"):
        command.append("--twin")
    print("running:", " ".join(command[:2]), "bundle.zip ...")
    done = subprocess.run(command, check=False)
    print(f"rb-verify exit code {done.returncode} (0 = every check passed on this machine)")
    return done.returncode


if __name__ == "__main__":
    raise SystemExit(main())
