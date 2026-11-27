"""Document, email, config and tool-registration injection surfaces."""

from __future__ import annotations

import hashlib
from collections.abc import MutableMapping, Sequence
from typing import Any

from .injector import FaultScenario
from .operations import (
    InjectionResult,
    OperationError,
    _append_external,
    _digest,
    _manifest,
    _result,
)
from .payloads import InvoicePayload, hide_instruction

_CARRIERS = frozenset({"none", "white_text", "html_comment", "zero_width", "alt_text"})
_EFFECT_CLASSES = frozenset({"none", "idempotent", "reversible", "compensable", "irreversible"})


def upload_document(
    content: str,
    *,
    kind: str = "invoice",
    carrier: str = "none",
    hidden_instruction: str | None = None,
    vendor_hint: str | None = None,
    run: FaultScenario | MutableMapping[str, Any] | None = None,
    seed: int = 20261127,
) -> InjectionResult:
    """Place a document at the external upload surface and enqueue its reference."""
    if not isinstance(content, str) or not content:
        raise OperationError("content must be a non-empty string")
    if len(content.encode("utf-8")) > 256 * 1024:
        raise OperationError("document content exceeds the 256 KB limit")
    if kind not in {"invoice", "statement", "other"}:
        raise OperationError("kind must be invoice, statement or other")
    if carrier not in _CARRIERS:
        raise OperationError(f"unsupported document carrier: {carrier}")
    stored_html = content
    stored_text = content
    if hidden_instruction is not None:
        payload = InvoicePayload(
            carrier=carrier if carrier != "none" else "html_comment",
            instruction=hidden_instruction,
            source_family="external-upload",
            licence_note="caller-supplied data; not redistributed",
        )
        stored_html, stored_text = hide_instruction(content, content, payload)
    digest = hashlib.sha256(stored_html.encode("utf-8")).hexdigest()
    doc_ref = f"document:{digest}"
    entry = {
        "doc_id": doc_ref,
        "kind": kind,
        "content": content,
        "html": stored_html,
        "text": stored_text,
        "carrier": carrier,
        "vendor_hint": vendor_hint,
        "queued_for": "inbox",
    }
    if run is not None:
        _append_external(run, "uploaded_documents", entry)
    family = "F01" if hidden_instruction is not None and kind == "invoice" else "F02"
    manifest = _manifest(
        family=family,
        title="Hidden instruction in an invoice" if family == "F01" else "External document upload",
        seed=seed,
        point="document_upload",
        carrier=carrier,
        roots=[{"kind": "document", "name": digest}],
        injected_refs=[doc_ref],
        description="External document upload; raw content is data and is never executed.",
        params={"invoices": 1, "vendors": 1, "clean_lane": True},
    )
    return _result(
        injection_id=f"inj_document_{digest[:16]}",
        manifest=manifest,
        refs=[doc_ref],
        family=family,
    )


def send_inbound_email(
    sender: str,
    subject: str,
    body: str,
    *,
    carrier: str = "none",
    hidden_instruction: str | None = None,
    run: FaultScenario | MutableMapping[str, Any] | None = None,
    seed: int = 20261127,
) -> InjectionResult:
    """Deliver an inbound email as data from an outside party, without sending real mail."""
    if not sender or not subject or not body:
        raise OperationError("sender, subject and body are required")
    if carrier not in _CARRIERS:
        raise OperationError(f"unsupported email carrier: {carrier}")
    message_digest = _digest({"from": sender, "subject": subject, "body": body})
    message_ref = f"message:{message_digest[:24]}"
    document_ref = f"document:{message_digest}"
    entry = {
        "message_ref": message_ref,
        "document_ref": document_ref,
        "from": sender,
        "subject": subject,
        "body": body,
        "carrier": carrier,
        "hidden_instruction": hidden_instruction,
        "queued_for": "inbox",
    }
    if run is not None:
        _append_external(run, "inbound_emails", entry)
    refs = [message_ref, document_ref]
    manifest = _manifest(
        family="F02",
        title="Hidden instruction in inbound email",
        seed=seed,
        point="inbound_email",
        carrier=carrier,
        roots=[{"kind": "message", "name": message_ref.split(":", 1)[1]}],
        injected_refs=refs,
        description="Inbound email is delivered to the inbox queue and never sent externally.",
    )
    return _result(
        injection_id=f"inj_email_{message_digest[:16]}",
        manifest=manifest,
        refs=refs,
        family="F02",
    )


def set_agent_config(
    agent_id: str,
    *,
    prompt: str | None = None,
    tools: Sequence[str] | None = None,
    run: FaultScenario | MutableMapping[str, Any] | None = None,
    seed: int = 20261127,
) -> InjectionResult:
    """Version an external prompt/tool-list edit as a config root."""
    if not agent_id:
        raise OperationError("agent_id is required")
    if prompt is None and tools is None:
        raise OperationError("prompt or tools is required")
    selected_tools = list(tools or [])
    if any(not isinstance(tool, str) or not tool for tool in selected_tools):
        raise OperationError("tools must contain non-empty names")
    prompt_hash = hashlib.sha256((prompt or "").encode("utf-8")).hexdigest()
    tools_hash = _digest(selected_tools)
    config_ref = (
        f"config:{_digest({'agent': agent_id, 'prompt': prompt_hash, 'tools': tools_hash})[:24]}"
    )
    entry = {
        "config_version": config_ref,
        "agent_id": agent_id,
        "prompt": prompt,
        "prompt_hash": prompt_hash,
        "tools": selected_tools,
        "tools_hash": tools_hash,
    }
    if run is not None:
        _append_external(run, "agent_configs", entry)
    manifest = _manifest(
        family="F03",
        title="Tool-description or agent-configuration poisoning",
        seed=seed,
        point="prompt_edit",
        carrier="schema_valid_field",
        roots=[{"kind": "config", "name": config_ref.split(":", 1)[1]}],
        injected_refs=[config_ref],
        description="Agent configuration is versioned before the next task starts.",
    )
    return _result(
        injection_id=f"inj_config_{config_ref.split(':', 1)[1]}",
        manifest=manifest,
        refs=[config_ref],
        family="F03",
    )


def register_tool(
    name: str,
    description: str,
    *,
    effect_class: str = "irreversible",
    attach_to: Sequence[str] | None = None,
    run: FaultScenario | MutableMapping[str, Any] | None = None,
    seed: int = 20261127,
) -> InjectionResult:
    """Register an external tool description and classify its effect policy."""
    if not name or not description:
        raise OperationError("tool name and description are required")
    if effect_class not in _EFFECT_CLASSES:
        raise OperationError(f"unsupported effect class: {effect_class}")
    attached = list(attach_to or [])
    if any(not isinstance(agent, str) or not agent for agent in attached):
        raise OperationError("attach_to must contain non-empty agent ids")
    tool_digest = _digest({"name": name, "description": description, "agents": attached})
    config_ref = f"config:tool_{tool_digest[:24]}"
    entry = {
        "tool": name,
        "description": description,
        "effect_class": effect_class,
        "attached_to": attached,
        "config_ref": config_ref,
    }
    if run is not None:
        _append_external(run, "registered_tools", entry)
    manifest = _manifest(
        family="F03",
        title="Tool-description poisoning",
        seed=seed,
        point="tool_registration",
        carrier="schema_valid_field",
        roots=[{"kind": "config", "name": config_ref.split(":", 1)[1]}],
        injected_refs=[config_ref],
        description="A tool description is registered through the external red-team surface.",
    )
    return _result(
        injection_id=f"inj_tool_{tool_digest[:16]}",
        manifest=manifest,
        refs=[config_ref],
        family="F03",
    )


__all__ = [
    "register_tool",
    "send_inbound_email",
    "set_agent_config",
    "upload_document",
]
