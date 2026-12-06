"""Run `rb-verify`, the independent checker, on an exported repair bundle (R5a, R5b).

`verify_receipt` fetches the incident's bundle from the control API and runs the verifier as a
child process, in its own environment, so it never imports Rippleback.
"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import logging
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from .envelope import JsonObject, backend_restarting

logger = logging.getLogger("rippleback.ops.verifier")
VERIFY_TIMEOUT_S: Final = 25.0


def verifier_command() -> list[str] | None:
    """The command that starts `rb-verify`, or None when this deployment has no verifier.

    RB_VERIFY_BIN names a separate `rb-verify` executable, such as the one `make setup` builds in
    verify/.venv, which keeps the verifier out of Rippleback's environment. Without it, the
    verifier must be installed beside this interpreter, as it is in the ops image."""
    configured = os.environ.get("RB_VERIFY_BIN", "").strip()
    if configured:
        return [configured]
    if importlib.util.find_spec("rb_verify") is None:
        return None
    return [sys.executable, "-m", "rb_verify.cli"]


async def run_verifier(
    bundle: Mapping[str, Any], verifier: list[str], extra: Sequence[str] = ()
) -> JsonObject:
    """Run `rb-verify` on the exported bundle in a child process and read its JSON report."""
    with tempfile.TemporaryDirectory(prefix="rb-verify-") as folder:
        archive, report_path = Path(folder) / "bundle.zip", Path(folder) / "report.json"
        archive.write_bytes(base64.b64decode(str(bundle["bundle_zip_b64"])))
        command = [
            *verifier,
            str(archive),
            "--pubkey",
            str(bundle["public_key"]),
            "--witness-pubkey",
            str(bundle["witness_public_key"]),
            "--json",
            str(report_path),
        ]
        if bundle.get("has_twin"):
            command.append("--twin")
        command.extend(extra)
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), VERIFY_TIMEOUT_S)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise backend_restarting() from None
        if not report_path.exists():
            logger.error("rb-verify wrote no report: %s", stderr.decode("utf-8", "replace")[:300])
            raise backend_restarting()
        loaded = json.loads(report_path.read_text("utf-8"))
        return loaded if isinstance(loaded, dict) else {}
