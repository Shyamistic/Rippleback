"""Run the independent `rb-verify` on an exported bundle, as a child process."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import logging
import os
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from .control import ConsoleError

__all__ = ["run_verifier", "verifier_command"]

logger = logging.getLogger("rippleback.console_api")
TIMEOUT_S: Final = 30.0


def verifier_command() -> list[str] | None:
    """`RB_VERIFY_BIN` names a separate rb-verify executable; otherwise `rb_verify` must be
    installed beside this interpreter (the console image installs it)."""
    configured = os.environ.get("RB_VERIFY_BIN", "").strip()
    if configured:
        return [configured]
    if importlib.util.find_spec("rb_verify") is None:
        return None
    return [sys.executable, "-m", "rb_verify.cli"]


async def run_verifier(bundle: Mapping[str, Any], command: list[str]) -> dict[str, Any]:
    """The verifier's JSON report for the bundle the control API exported."""
    with tempfile.TemporaryDirectory(prefix="rb-console-verify-") as folder:
        archive, report_path = Path(folder) / "bundle.zip", Path(folder) / "report.json"
        archive.write_bytes(base64.b64decode(str(bundle["bundle_zip_b64"])))
        args = [
            *command,
            str(archive),
            "--pubkey",
            str(bundle["public_key"]),
            "--witness-pubkey",
            str(bundle["witness_public_key"]),
            "--json",
            str(report_path),
        ]
        if bundle.get("has_twin"):
            args.append("--twin")
        process = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), TIMEOUT_S)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise ConsoleError(
                502, "VERIFIER_TIMEOUT", "rb-verify did not finish in time"
            ) from None
        if not report_path.exists():
            logger.error("rb-verify wrote no report: %s", stderr.decode("utf-8", "replace")[:300])
            raise ConsoleError(502, "VERIFIER_FAILED", "rb-verify wrote no report")
        report = json.loads(report_path.read_text("utf-8"))
        return report if isinstance(report, dict) else {}
