"""Lenient argument parsing for tool calls (decision OPS-08).

Assistants differ in how they type arguments: some send numbers as strings, some send `null` for
an omitted value, some add arguments the schema does not name. Every accessor here accepts the
reasonable forms and rejects the rest with an `invalid_input` error that names the argument in
plain words. Unknown arguments are ignored.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from .envelope import invalid_input

_TRUE: Final = frozenset({"true", "yes", "1", "on"})
_FALSE: Final = frozenset({"false", "no", "0", "off"})
_ID: Final = re.compile(r"^[A-Za-z0-9._:#@-]{1,160}$")


class Args:
    """Read-only access to one call's arguments. `None` values count as absent."""

    def __init__(self, raw: Mapping[str, Any] | None) -> None:
        self._raw: dict[str, Any] = {
            str(key): value for key, value in (raw or {}).items() if value is not None
        }

    def has(self, name: str) -> bool:
        return name in self._raw

    def string(
        self,
        name: str,
        *,
        required: bool = False,
        max_length: int = 160,
        default: str | None = None,
    ) -> str | None:
        value = self._raw.get(name)
        if value is None:
            if required:
                raise invalid_input(f"The argument '{name}' is required.")
            return default
        if isinstance(value, bool) or not isinstance(value, str | int | float):
            raise invalid_input(f"The argument '{name}' must be text.")
        text = str(value).strip()
        if not text:
            if required:
                raise invalid_input(f"The argument '{name}' must not be empty.")
            return default
        if len(text) > max_length:
            raise invalid_input(
                f"The argument '{name}' is too long; the limit is {max_length} characters."
            )
        return text

    def required_string(self, name: str, *, max_length: int = 160) -> str:
        value = self.string(name, required=True, max_length=max_length)
        assert value is not None
        return value

    def identifier(
        self, name: str, *, prefix: str | None = None, required: bool = True
    ) -> str | None:
        """An id such as `payments` or `agent:payments`. The prefix, if given, is removed."""
        text = self.string(name, required=required)
        if text is None:
            return None
        if prefix is not None and text.startswith(f"{prefix}:"):
            text = text[len(prefix) + 1 :]
        if not text or not _ID.match(text):
            raise invalid_input(
                f"The argument '{name}' must be an id made of letters, digits and . _ : - only."
            )
        return text

    def required_identifier(self, name: str, *, prefix: str | None = None) -> str:
        value = self.identifier(name, prefix=prefix, required=True)
        assert value is not None
        return value

    def integer(
        self,
        name: str,
        *,
        default: int | None = None,
        minimum: int | None = None,
        maximum: int | None = None,
    ) -> int | None:
        value = self._raw.get(name)
        if value is None:
            return default
        number = _as_int(value)
        if number is None:
            raise invalid_input(f"The argument '{name}' must be a whole number.")
        if minimum is not None and number < minimum:
            raise invalid_input(f"The argument '{name}' must be at least {minimum}.")
        if maximum is not None and number > maximum:
            raise invalid_input(f"The argument '{name}' must be at most {maximum}.")
        return number

    def boolean(self, name: str, *, default: bool) -> bool:
        value = self._raw.get(name)
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in _TRUE:
                return True
            if lowered in _FALSE:
                return False
        raise invalid_input(f"The argument '{name}' must be true or false.")

    def choice(self, name: str, choices: Sequence[str], *, default: str) -> str:
        text = self.string(name, default=default)
        assert text is not None
        lowered = text.lower()
        for option in choices:
            if option.lower() == lowered:
                return option
        listed = ", ".join(f"'{option}'" for option in choices)
        raise invalid_input(f"The argument '{name}' must be one of {listed}.")

    def number(self, name: str, *, minimum: float | None = None) -> float | None:
        value = self._raw.get(name)
        if value is None:
            return None
        number: float | None = None
        if isinstance(value, int | float) and not isinstance(value, bool):
            number = float(value)
        elif isinstance(value, str):
            try:
                number = float(value.strip())
            except ValueError:
                number = None
        if number is None or not math.isfinite(number):
            raise invalid_input(f"The argument '{name}' must be a number.")
        if minimum is not None and number < minimum:
            raise invalid_input(f"The argument '{name}' must be at least {minimum:g}.")
        return number

    def mapping(self, name: str) -> dict[str, Any]:
        value = self._raw.get(name)
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise invalid_input(f"The argument '{name}' must be an object.")
        return {str(key): item for key, item in value.items()}

    def string_list(self, name: str, *, max_items: int = 50, max_length: int = 160) -> list[str]:
        value = self._raw.get(name)
        if value is None:
            return []
        if isinstance(value, str):
            items: list[object] = [part for part in value.split(",") if part.strip()]
        elif isinstance(value, list | tuple):
            items = list(value)
        else:
            raise invalid_input(f"The argument '{name}' must be a list of text values.")
        if len(items) > max_items:
            raise invalid_input(f"The argument '{name}' accepts at most {max_items} values.")
        result: list[str] = []
        for item in items:
            if isinstance(item, bool) or not isinstance(item, str | int):
                raise invalid_input(f"The argument '{name}' must be a list of text values.")
            text = str(item).strip()
            if not text or len(text) > max_length:
                raise invalid_input(
                    f"Each value of '{name}' must be 1 to {max_length} characters long."
                )
            result.append(text)
        return result


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?\d{1,18}", text):
            return int(text)
    return None
