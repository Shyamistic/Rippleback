"""The damage set: a pure closure() over a ledger view (W06).

Contract: contracts/closure_spec.md (revision 2), with test vectors in
contracts/fixtures/closure/closure_examples.json. No I/O, no clock, no model: given the same view
and roots, every implementation must return the same set.
"""

from rippleback.closure.bundle import BundleError, read_bundle
from rippleback.closure.damage import DamageSet, LogRange, Member, Rule, Via, damage_set_hash
from rippleback.closure.engine import ExtensionError, UnresolvedRootError, closure, extend
from rippleback.closure.events import (
    LedgerEvent,
    MalformedEventError,
    TaskInput,
    TaskOutput,
    parse_event,
)
from rippleback.closure.memview import InMemoryLedgerView, ViewError
from rippleback.closure.refs import InvalidRefError, ObjRef
from rippleback.closure.view import (
    ClosureView,
    EffectInfo,
    Footprint,
    LedgerView,
    TaskInfo,
    VersionInfo,
    VersionMeta,
    VersionSite,
)

__all__: list[str] = [
    "BundleError",
    "ClosureView",
    "DamageSet",
    "EffectInfo",
    "ExtensionError",
    "Footprint",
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
    "UnresolvedRootError",
    "VersionInfo",
    "VersionMeta",
    "VersionSite",
    "Via",
    "ViewError",
    "closure",
    "damage_set_hash",
    "extend",
    "parse_event",
    "read_bundle",
]
