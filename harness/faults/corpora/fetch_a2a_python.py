"""Fetch the pinned official A2A Python SDK source."""

try:
    from .fetch_common import cli
except ImportError:  # pragma: no cover - direct script execution
    from fetch_common import cli


if __name__ == "__main__":
    raise SystemExit(cli("a2a_python"))
