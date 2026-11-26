"""The damage set: the output of `closure()` (contracts/closure_spec.md section 6)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

import rfc8785

from rippleback.closure.refs import ObjRef

Rule = Literal["R1", "R2", "R3", "R4"]
Refinement = Literal["P2"]

RULE_RANK: Final[Mapping[Rule, int]] = {"R1": 0, "R2": 1, "R3": 2, "R4": 3}
"""Rule order for the attribution tie-break of decision D00-13: R1 < R2 < R3 < R4."""


@dataclass(frozen=True, slots=True)
class Via:
    """The edge that put a member in the set: the cause reference and the event's `seq`."""

    from_ref: ObjRef
    event_seq: int


@dataclass(frozen=True, slots=True)
class Member:
    """One member with its attribution. Roots carry rule R1 and no edge.

    `refinement` is `"P2"` when the attributed edge is a `queue.claim` read decided by the
    Proposition 2 refinement. `fault_only` marks a task that exists only because of the fault
    (decision D00-11): repair cancels it instead of redoing it.
    """

    ref: ObjRef
    rule: Rule
    via: Via | None
    fault_only: bool = False
    refinement: Refinement | None = None

    def to_json(self) -> dict[str, object]:
        """The member object of closure_spec.md section 6 and receipt.schema.json."""
        out: dict[str, object] = {"ref": self.ref, "rule": self.rule}
        if self.refinement is not None:
            out["refinement"] = self.refinement
        out["via"] = (
            None
            if self.via is None
            else {"from": self.via.from_ref, "event_seq": self.via.event_seq}
        )
        out["fault_only"] = self.fault_only
        return out


@dataclass(frozen=True, slots=True)
class LogRange:
    """The first and last `seq` of the view the closure was computed over."""

    from_seq: int
    to_seq: int


def damage_set_hash(refs: Iterable[ObjRef]) -> str:
    """SHA-256 of the RFC 8785 encoding of the member references sorted as ASCII strings."""
    return hashlib.sha256(rfc8785.dumps(sorted(set(refs)))).hexdigest()


@dataclass(frozen=True, slots=True)
class DamageSet:
    """C(X) with one attribution per member.

    Members are ordered roots first (by reference), then by the `seq` of their edge, then by
    reference. The order is for presentation only; `damage_set_hash` does not depend on it.
    """

    roots: tuple[ObjRef, ...]
    members: tuple[Member, ...]
    log_range: LogRange | None
    _index: dict[ObjRef, Member] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_index", {member.ref: member for member in self.members})

    def __contains__(self, ref: object) -> bool:
        return ref in self._index

    def __iter__(self) -> Iterator[Member]:
        return iter(self.members)

    def __len__(self) -> int:
        return len(self.members)

    @property
    def refs(self) -> frozenset[ObjRef]:
        return frozenset(self._index)

    def member(self, ref: ObjRef) -> Member | None:
        return self._index.get(ref)

    @property
    def fault_only_tasks(self) -> frozenset[ObjRef]:
        return frozenset(member.ref for member in self.members if member.fault_only)

    @property
    def damage_set_hash(self) -> str:
        return damage_set_hash(self._index)

    def to_json(self) -> dict[str, object]:
        """The damage-set object of closure_spec.md section 6."""
        log_range = (
            None
            if self.log_range is None
            else {"from_seq": self.log_range.from_seq, "to_seq": self.log_range.to_seq}
        )
        return {
            "roots": list(self.roots),
            "log_range": log_range,
            "members": [member.to_json() for member in self.members],
            "damage_set_hash": self.damage_set_hash,
        }
