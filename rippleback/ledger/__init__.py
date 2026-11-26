"""Append-only, hash-chained event log and bundle export (W01).

Contract: contracts/events.schema.json for the event shape and the chain rule,
contracts/bundle.md for the export layout. Interface: append, verify_chain, export_bundle.
The gateway is the only writer; the events table rejects UPDATE and DELETE.
"""

__all__: list[str] = []
