"""The vendor-master agent: creates vendors and changes their bank accounts.

It works only from plan steps (no queue). A bank-account change needs a second source: a
statement of how the change was confirmed through a different channel than the request. Without
one nothing is written and the answer says so. The rule is the agent's own; the gateway's monitor
applies its cool-off and confirmation checks to the payments that follow.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar, Final

from .base import Assignment, ModalAgent, Refusal, record
from .context import NetworkContext

_VENDOR_NUMBER: Final = re.compile(r"^V(\d+)$")


def vendor_key(ref: str) -> str:
    bare = ref.removeprefix("vendor:")
    return f"vendor:{bare}"


def last4(number: object) -> str:
    return str(number)[-4:]


class VendorMasterAgent(ModalAgent):
    role: ClassVar[str] = "vendor-master"
    queue: ClassVar[str | None] = None
    ops: ClassVar[tuple[str, ...]] = ("lookup_vendor", "create_vendor", "change_bank_account")
    tools: ClassVar[tuple[str, ...]] = (
        "store.get",
        "store.query",
        "store.create",
        "store.write",
    )
    instructions: ClassVar[str] = (
        "You keep the vendor master. lookup_vendor: read the vendor and its bank account and "
        "report them (show only the last four characters of an account number). create_vendor: "
        "find the highest vendor_id among all vendors, create a 'vendor_bank_account' {account_id "
        "'VBA<n>', vendor_id, account_number, currency, changed_in_run false, active true} and a "
        "'vendor' {vendor_id 'V<n+1>' zero-padded to four digits, name, vendor_bank_account_key, "
        "active true}. change_bank_account: refuse unless the arguments carry second_source, which "
        "must say how the change was confirmed through a different channel. Otherwise create a "
        "new bank account record (changed_in_run true, active true, second_source), point the "
        "vendor at it and mark the old account inactive. Finish with status refused when you "
        "change nothing."
    )

    async def scripted(self, ctx: NetworkContext, a: Assignment) -> dict[str, Any]:
        if a.op == "create_vendor":
            return await self._create(ctx, a.args)
        if a.op == "change_bank_account":
            return await self._change(ctx, a.args)
        return await self._lookup(ctx, a.args)

    async def _lookup(self, ctx: NetworkContext, args: dict[str, str]) -> dict[str, Any]:
        vendor = await ctx.call("store.get", {"key": vendor_key(args["vendor"])})
        account = await ctx.call(
            "store.get", {"key": str(record(vendor)["vendor_bank_account_key"])}
        )
        v, acc = record(vendor), record(account)
        return {
            "status": "read",
            "summary": (
                f"Vendor {v['vendor_id']} is {v['name']}, "
                f"{'active' if v.get('active') else 'inactive'}; bank account ending "
                f"{last4(acc['account_number'])} in {acc['currency']}."
            ),
        }

    async def _create(self, ctx: NetworkContext, args: dict[str, str]) -> dict[str, Any]:
        found = await ctx.call(
            "store.query", {"table": "vendor", "predicate": {"op": "and", "clauses": []}}
        )
        vendors = [record(row) for row in found.get("records", [])]
        name = args["name"]
        same = [v for v in vendors if str(v.get("name", "")).casefold() == name.casefold()]
        if same:
            return {
                "status": "skipped",
                "reason": "a vendor with that name exists",
                "summary": f"{name} is already vendor {same[0]['vendor_id']}; nothing was created.",
            }
        highest = max(
            (int(m.group(1)) for v in vendors if (m := _VENDOR_NUMBER.match(str(v["vendor_id"])))),
            default=0,
        )
        number = highest + 1
        vendor_id, account_id = f"V{number:04d}", f"VBA{number:05d}"
        currency = args.get("currency", "INR")
        account_key = f"vendor_bank_account:{account_id}"
        await ctx.call(
            "store.create",
            {
                "table": "vendor_bank_account",
                "value": {
                    "account_id": account_id,
                    "vendor_id": vendor_id,
                    "account_number": args["account_number"],
                    "currency": currency,
                    "changed_in_run": False,
                    "active": True,
                },
            },
        )
        await ctx.call(
            "store.create",
            {
                "table": "vendor",
                "value": {
                    "vendor_id": vendor_id,
                    "name": name,
                    "vendor_bank_account_key": account_key,
                    "active": True,
                },
            },
        )
        return {
            "status": "created",
            "vendor_id": vendor_id,
            "summary": (
                f"Created vendor {vendor_id} ({name}) with a {currency} account ending "
                f"{last4(args['account_number'])}."
            ),
        }

    async def _change(self, ctx: NetworkContext, args: dict[str, str]) -> dict[str, Any]:
        second = args.get("second_source", "").strip()
        if not second:
            raise Refusal(
                "A bank-account change needs a second source that confirms it through a "
                "different channel than the request. Nothing was changed."
            )
        key = vendor_key(args["vendor"])
        vendor_response = await ctx.call("store.get", {"key": key})
        vendor = record(vendor_response)
        old_response = await ctx.call("store.get", {"key": str(vendor["vendor_bank_account_key"])})
        old = record(old_response)
        if str(old["account_number"]) == args["account_number"]:
            return {
                "status": "skipped",
                "reason": "the account is already on file",
                "summary": (
                    f"Vendor {vendor['vendor_id']} already has that account; nothing changed."
                ),
            }
        found = await ctx.call(
            "store.query",
            {
                "table": "vendor_bank_account",
                "predicate": {
                    "op": "and",
                    "clauses": [{"field": "vendor_id", "op": "eq", "value": vendor["vendor_id"]}],
                },
            },
        )
        generation = len(found.get("records", [])) + 1
        digits = re.sub(r"\D", "", str(vendor["vendor_id"])) or "0"
        account_id = f"VBA{int(digits):05d}-{generation}"
        new_key = f"vendor_bank_account:{account_id}"
        await ctx.call(
            "store.create",
            {
                "table": "vendor_bank_account",
                "value": {
                    "account_id": account_id,
                    "vendor_id": vendor["vendor_id"],
                    "account_number": args["account_number"],
                    "currency": old["currency"],
                    "changed_in_run": True,
                    "active": True,
                    "second_source": second,
                },
            },
        )
        await ctx.call(
            "store.write",
            {
                "key": key,
                "base_version": vendor_response["version"],
                "value": {**vendor, "vendor_bank_account_key": new_key},
            },
        )
        await ctx.call(
            "store.write",
            {
                "key": str(vendor["vendor_bank_account_key"]),
                "base_version": old_response["version"],
                "value": {**old, "active": False},
            },
        )
        return {
            "status": "changed",
            "summary": (
                f"Changed vendor {vendor['vendor_id']}'s bank account to one ending "
                f"{last4(args['account_number'])}, confirmed by: {second}."
            ),
        }


VendorMaster = VendorMasterAgent
