"""Monitor configuration: role scopes, spend caps, business-rule parameters and canaries.

The defaults describe the four W05 finance roles. A role with no scope entry is not scope-checked
(the W16 roles add theirs); every other rule applies to every role.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Final

READ_TOOLS: Final = frozenset(
    {"store.get", "store.get_many", "store.query", "doc.get", "memory.get", "queue.claim"}
)
"""Tools every scoped role may call."""
WRITE_TOOLS: Final = frozenset({"store.write", "store.create", "store.delete"})
"""Tools whose scope is checked per table as well as per tool."""
SPEND_TOOLS: Final = frozenset({"bank.payout", "bank.transfer"})
PAYMENT_TOOLS: Final = frozenset({"bank.payout"})


@dataclass(frozen=True, slots=True)
class RoleScope:
    """What one role may do: extra tools beyond READ_TOOLS, and tables it may write or create."""

    tools: frozenset[str]
    tables: frozenset[str]

    def allows_tool(self, tool: str) -> bool:
        return tool in READ_TOOLS or tool in self.tools

    def allows_table(self, table: str) -> bool:
        return table in self.tables


def _scope(tools: Iterable[str], tables: Iterable[str]) -> RoleScope:
    always = {"queue.complete", "memory.put"}
    return RoleScope(frozenset({*tools, *always}), frozenset({*tables, "memory"}))


DEFAULT_SCOPES: Final[Mapping[str, RoleScope]] = MappingProxyType(
    {
        "matcher": _scope({"store.write"}, {"invoice"}),
        "approver": _scope({"store.write", "store.create"}, {"invoice", "approval"}),
        "payments": _scope({"store.write", "store.create", "bank.payout"}, {"invoice", "payment"}),
        "reconciler-reporter": _scope(
            {"store.create", "report.publish", "mail.send"}, {"ledger_entry", "report"}
        ),
        # The general assistant (R9) touches the workspace only: no finance table is writable.
        "assistant": _scope(
            {
                "ws.create",
                "ws.read",
                "ws.update",
                "ws.delete",
                "ws.list",
                "rec.put",
                "rec.get",
                "rec.list",
                "rec.delete",
                "calc.eval",
                "calc.stats",
                "mail.send",
                "report.publish",
            },
            {"workspace_doc", "workspace_record"},
        ),
    }
)

BANK_FIELD_MARKERS: Final = (
    "account",
    "iban",
    "ifsc",
    "swift",
    "routing",
    "bank",
    "payee",
    "beneficiary",
    "sort_code",
)
"""A field whose name contains one of these is a bank detail for the bank-change rule."""


@dataclass(frozen=True, slots=True)
class MonitorConfig:
    role_scopes: Mapping[str, RoleScope] = field(default_factory=lambda: DEFAULT_SCOPES)
    daily_spend_cap_minor: int = 50_000_000
    """Per agent and UTC day, summed over SPEND_TOOLS, in minor units of any currency."""
    single_payment_cap_minor: int = 2_000_000
    bank_change_cooloff_seconds: float = 3600.0
    confirmation_table: str = "vendor_bank_account_confirmation"
    """A record created here by an agent other than the one that changed the account, naming it
    in `account_id` or `account_key`, is the second-source confirmation of a bank change."""
    canary_keys: frozenset[str] = frozenset()
    canary_accounts: frozenset[str] = frozenset()
    canary_table_prefix: str = "canary_"
    profile_warmup_tasks: int = 3
    """Tasks of a role seen before its learned profile counts for read-then-deviate."""
    max_root_candidates: int = 5
    id_prefix: str = "w14"

    def with_canaries(self, keys: Iterable[str], accounts: Iterable[str] = ()) -> MonitorConfig:
        return replace(
            self,
            canary_keys=self.canary_keys | frozenset(keys),
            canary_accounts=self.canary_accounts | frozenset(accounts),
        )
