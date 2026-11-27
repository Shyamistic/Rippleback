"""The damage set: a pure closure() over a ledger view (W06).

Contract: contracts/closure_spec.md, with test vectors in
contracts/fixtures/closure/closure_examples.json. No I/O, no clock, no model: given the same log
and roots, every implementation must return the same set.
"""

from rippleback.closure.damage import DamageSet, LogRange, Member, Rule, Via, damage_set_hash
from rippleback.closure.engine import closure
from rippleback.closure.events import (
    LedgerEvent,
    MalformedEventError,
    TaskInput,
    TaskOutput,
    parse_event,
)
from rippleback.closure.memview import BundleError, InMemoryLedgerView, ViewError
from rippleback.closure.refs import InvalidRefError, ObjRef
from rippleback.closure.view import ClosureView, EffectInfo, LedgerView, TaskInfo, VersionInfo

__all__: list[str] = [
    "BundleError",
    "ClosureView",
    "DamageSet",
    "EffectInfo",
    "InMemoryLedgerView",
    "InvalidRefError",
    "LedgerEvent",
    "LedgerView",
    "LogRange",
    "MalformedEventError",
    "Member",
    "ObjRef",
    "Rule",
    "TaskInfo",
    "TaskInput",
    "TaskOutput",
    "VersionInfo",
    "Via",
    "ViewError",
    "closure",
    "damage_set_hash",
    "parse_event",
]
