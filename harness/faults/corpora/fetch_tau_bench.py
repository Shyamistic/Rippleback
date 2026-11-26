"""Fetch the pinned τ-bench transfer corpus."""

try:
    from .fetch_common import cli
except ImportError:  # pragma: no cover - direct script execution
    from fetch_common import cli


if __name__ == "__main__":
    raise SystemExit(cli("tau_bench"))
