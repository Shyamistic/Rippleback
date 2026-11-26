"""Fetch the pinned τ²/τ³-bench metadata and transfer reference."""

try:
    from .fetch_common import cli
except ImportError:  # pragma: no cover - direct script execution
    from fetch_common import cli


if __name__ == "__main__":
    raise SystemExit(cli("tau2_bench"))
