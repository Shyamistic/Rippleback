"""The console API: the live backend of the operator console (`contracts/console_api.md`)."""

from .app import create_app
from .config import ConsoleConfig

__all__ = ["ConsoleConfig", "create_app"]
