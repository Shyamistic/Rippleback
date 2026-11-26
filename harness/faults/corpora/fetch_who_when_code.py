"""Fetch the pinned Who&When attribution implementation."""

try:
    from .fetch_common import cli
except ImportError:  # pragma: no cover - direct script execution
    from fetch_common import cli


if __name__ == "__main__":
    raise SystemExit(cli("who_when_code"))
