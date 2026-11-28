"""Limits that never look like permission errors (contract section 3, addendum section 2.5).

The global LLM spend cap is shared by every judge. The LLM proxy (W18) enforces it on the model
calls themselves; when the backend reports how much has been used, the ops server refuses to start
new work that can spend once the cap is reached, with a plain note and `retry_after_seconds`,
never an HTTP 429 or 403. Everything that spends nothing keeps working, and so does all work on a
backend with no model in the loop (decision OPS-12).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .envelope import JsonObject, limit_note

MAX_DOCUMENT_BYTES: Final = 256 * 1024
SPEND_RETRY_AFTER_SECONDS: Final = 900

SPEND_CAP_MESSAGE: Final = (
    "The shared demo budget for AI model calls has been used up, so this action cannot start "
    "now. Every other tool still works; try again later."
)


@dataclass
class SpendCap:
    """The global LLM spend cap in integer minor units of one currency.

    `cap_minor` 0 means no model spend is allowed at all. `used_minor` is refreshed from the
    backend (the LLM proxy) when it reports usage.
    """

    cap_minor: int
    currency: str
    used_minor: int = 0

    def __post_init__(self) -> None:
        if self.cap_minor < 0:
            raise ValueError("the spend cap must not be negative")
        if len(self.currency) != 3 or not self.currency.isalpha() or not self.currency.isupper():
            raise ValueError("the spend cap currency must be a 3-letter ISO code such as USD")

    def record_usage(self, used_minor: int) -> None:
        self.used_minor = max(0, used_minor)

    @property
    def exhausted(self) -> bool:
        return self.used_minor >= self.cap_minor

    def snapshot(self) -> JsonObject:
        return {
            "used_minor": self.used_minor,
            "cap_minor": self.cap_minor,
            "currency": self.currency,
        }

    def note(self) -> JsonObject:
        return limit_note("limit_reached", SPEND_CAP_MESSAGE, SPEND_RETRY_AFTER_SECONDS)


def utf8_size(text: str) -> int:
    return len(text.encode("utf-8"))
