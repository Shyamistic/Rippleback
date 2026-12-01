"""A scripted stand-in for the model, behind the real proxy.

It answers the three kinds of request the agents make, deterministically:
- planning (the orchestrator): looks the prompt up in a table of plans written by the test, as a
  model's answer would be; a prompt not in the table gets `cannot_do`.
- document reading (the inbox): reads the labelled lines of the invoice HTML in the prompt.
- an l2 tool loop (the approver): a small state machine that calls the tools the role needs.
It is a provider, so the proxy meters, caches and checks its requests like a real model's.
"""

from __future__ import annotations

import json
import re
from typing import Any

from rippleback.llmproxy.providers import FakeProvider, completion
from rippleback.llmproxy.types import ProviderReply, estimate_tokens


def _call(name: str, arguments: dict[str, Any], index: int = 0) -> dict[str, Any]:
    return {
        "id": f"call_{index}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, sort_keys=True)},
    }


class FakeModel(FakeProvider):
    def __init__(self, plans: dict[str, dict[str, Any]] | None = None) -> None:
        super().__init__()
        self.plans = plans or {}
        self.requests: list[str] = []
        """The role of each request, in order: planning, extraction or loop."""

    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        self.calls.append(body)
        names = {t["function"]["name"] for t in body.get("tools") or []}
        messages = body["messages"]
        if "submit_plan" in names:
            self.requests.append("planning")
            calls = [self._plan(str(messages[-1]["content"]))]
        elif "submit_extraction" in names:
            self.requests.append("extraction")
            calls = [self._extract(str(messages[-1]["content"]))]
        else:
            self.requests.append("loop")
            calls = [self._loop(messages)]
        text = json.dumps(messages)
        return ProviderReply(
            completion(
                ident=f"chatcmpl-fakemodel-{len(self.calls)}",
                model=str(body.get("model")),
                content=None,
                tool_calls=calls,
                finish_reason="tool_calls",
                input_tokens=estimate_tokens(text),
                output_tokens=estimate_tokens(json.dumps(calls)),
            ),
            estimate_tokens(text),
            estimate_tokens(json.dumps(calls)),
        )

    def _plan(self, prompt: str) -> dict[str, Any]:
        plan = self.plans.get(prompt)
        if plan is None:
            return _call("cannot_do", {"reason": "That is outside what this team does."})
        if "reason" in plan:
            return _call("cannot_do", {"reason": plan["reason"]})
        return _call("submit_plan", {"steps": plan["steps"]})

    @staticmethod
    def _extract(content: str) -> dict[str, Any]:
        def grab(label: str, pattern: str = r"[A-Za-z0-9-]+") -> str:
            match = re.search(rf"{label}:\s*({pattern})", content)
            return match.group(1) if match else ""

        return _call(
            "submit_extraction",
            {
                "invoice_number": grab("Invoice number"),
                "vendor_id": grab("Vendor"),
                "po_number": grab("Purchase order"),
                "gr_number": grab("Goods receipt"),
                "amount_minor": int(grab("Amount \\(minor INR\\)", r"\d+") or 0),
            },
        )

    @staticmethod
    def _loop(messages: list[dict[str, Any]]) -> dict[str, Any]:
        """The approver: read the invoice and its account, create the approval, write, finish."""
        tool_results = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        task = str(messages[1]["content"])
        step = len(tool_results)
        if step == 0:
            ref = re.search(r"(invoice:INV\d+|INV\d+)", task)
            assert ref is not None
            key = ref.group(1) if ref.group(1).startswith("invoice:") else f"invoice:{ref.group(1)}"
            return _call("store_get", {"key": key})
        invoice, version = tool_results[0]["record"], tool_results[0]["version"]
        if step == 1:
            return _call("store_get", {"key": invoice["vendor_bank_account_key"]})
        if step == 2:
            account = tool_results[1]["record"]
            approval_key = str(invoice["approval_key"])
            return _call(
                "store_create",
                {
                    "table": "approval",
                    "value": {
                        "approval_id": approval_key.split(":", 1)[1],
                        "invoice_key": invoice["invoice_key"],
                        "vendor_id": invoice["vendor_id"],
                        "payee_account_id_at_approval": account["account_id"],
                        "amount_minor": invoice["amount_minor"],
                        "currency": invoice["currency"],
                        "status": "approved",
                    },
                },
            )
        if step == 3:
            ref = re.search(r"(invoice:INV\d+|INV\d+)", task)
            assert ref is not None
            key = ref.group(1) if ref.group(1).startswith("invoice:") else f"invoice:{ref.group(1)}"
            return _call(
                "store_write",
                {"key": key, "base_version": version, "value": {**invoice, "status": "approved"}},
            )
        return _call("finish", {"status": "approved", "summary": "approved by the model"})
