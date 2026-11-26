"""Object references: the `<kind>:<id>` grammar of contracts/events.schema.json (D00-06)."""

from __future__ import annotations

import re
from typing import Final, Literal, cast

ObjRef = str
"""A reference such as `version:v_bank1`. Always validated with `check_ref` at a boundary."""

RefKind = Literal["version", "document", "message", "effect", "task", "config", "queue_item"]

_REF_RE: Final = re.compile(
    r"^(version|document|message|effect|task|config|queue_item):[A-Za-z0-9._-]{1,128}$"
)
_ID_RE: Final = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class InvalidRefError(ValueError):
    """A string is not an object reference in the `obj_ref` grammar, or has the wrong kind."""


def check_ref(value: object, kind: RefKind | None = None) -> ObjRef:
    """Return `value` if it is a valid reference (of `kind`, when given), else raise."""
    if not isinstance(value, str) or _REF_RE.match(value) is None:
        raise InvalidRefError(f"not an object reference: {value!r}")
    if kind is not None and not value.startswith(kind + ":"):
        raise InvalidRefError(f"expected a {kind}: reference, got {value!r}")
    return value


def check_id(value: object) -> str:
    """Return `value` if it is a valid identifier (the `identifier` pattern), else raise."""
    if not isinstance(value, str) or _ID_RE.match(value) is None:
        raise InvalidRefError(f"not an identifier: {value!r}")
    return value


def ref_kind(ref: ObjRef) -> RefKind:
    """The kind part of a valid reference."""
    return cast(RefKind, check_ref(ref).split(":", 1)[0])


def ref_id(ref: ObjRef) -> str:
    """The identifier part of a valid reference."""
    return check_ref(ref).split(":", 1)[1]


def task_ref(task_id: str) -> ObjRef:
    """`task:<task_id>`."""
    return check_ref("task:" + check_id(task_id), "task")


def config_ref(config_version: str) -> ObjRef:
    """`config:<config_version>`: the object a `task_start` event makes an input of its task."""
    return check_ref("config:" + check_id(config_version), "config")
