"""The store side of the control API's document, upload and reset routes (R5b).

`StoreAdmin` works through the store's own methods (`put_document`, `doc_get`, `restore`,
`live_version`) with the store's events collected and dropped, as the harness seed does: the gateway
is the only writer of events (A4), and an admin act is not an agent's. Over PostgreSQL it also keeps
the baseline snapshot in `public.rb_baseline`, so a reset survives the restart it causes.

**The reset.** It does not touch the ledger, which is append-only (a trigger refuses updates and
deletes). It restores the store to the snapshot taken when the gateway first started on an empty
ledger: every record whose live version differs gets the baseline version's value back (a new
version, as a repair restore is), records written later are tombstoned, documents and queue items
return to their baseline, and the ledger head at that moment becomes the floor below which alerts
and tasks are hidden from the ops tools. The route's caller then restarts the gateway process, so
every in-memory structure (tasks, fences, approvals, intake, the monitor's state) starts clean. It
does not reset the effect server's outbox or the bank.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

import psycopg
from psycopg.types.json import Jsonb

from rippleback.store import PostgresStore, Store, StoreError

from .control_ops import NoBaseline, document_digest, register_known_agents

if TYPE_CHECKING:
    from .app import Gateway

logger = logging.getLogger(__name__)

INBOX_QUEUE: Final = "inbox"
_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS public.rb_baseline (
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    value JSONB NOT NULL,
    PRIMARY KEY (kind, key)
);
"""
_LOCK: Final = 834736221


class StoreAdmin:
    def __init__(self, store: Store, dsn: str | None = None) -> None:
        self.store = store
        self.dsn = dsn
        self.floor = 0
        self.has_baseline = False
        if dsn is not None:
            with psycopg.connect(dsn, autocommit=True) as connection:
                connection.execute("SELECT pg_advisory_lock(%s)", (_LOCK,))
                try:
                    connection.execute(_SCHEMA)
                finally:
                    connection.execute("SELECT pg_advisory_unlock(%s)", (_LOCK,))
                self.has_baseline = self._count(connection, "version") > 0
                row = connection.execute(
                    "SELECT value FROM public.rb_baseline WHERE kind = 'meta' AND key = 'floor'"
                ).fetchone()
                self.floor = int(row[0]["seq"]) if row else 0

    @staticmethod
    def _count(connection: psycopg.Connection[Any], kind: str) -> int:
        row = connection.execute(
            "SELECT count(*) FROM public.rb_baseline WHERE kind = %s", (kind,)
        ).fetchone()
        return int(row[0]) if row else 0

    # ----- documents -------------------------------------------------------------------------

    def document(self, doc_id: str) -> dict[str, Any] | None:
        try:
            with self.store.collect():
                found = self.store.doc_get(doc_id)
        except StoreError:
            return None
        document = found.get("document", {})
        return {
            "source": str(document.get("source", "store")),
            "html": str(document.get("html", "")),
            "text": str(document.get("text", "")),
        }

    def upload(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """Store a document and put it in front of the inbox agent.

        The document gets its own id (the hash of its HTML). It also replaces the document of the
        invoice next in the inbox queue, because that is the document the inbox agent reads next:
        the eight-agent flow reads a document through an invoice record, and an invoice record
        needs a purchase order and a goods receipt an upload cannot invent. With no inbox queue
        (or no PostgreSQL) the document is stored and nothing replaces.
        """
        html, text = str(document["html"]), str(document["text"])
        doc_id = document_digest(html)
        stored = {
            "doc_id": doc_id,
            "invoice_key": None,
            "html": html,
            "text": text,
            "source": str(document.get("source", "upload")),
        }
        with self.store.collect():
            target = self._next_inbox_document()
            if target is not None and document.get("mode") == "append":
                original = self.store.doc_get(target[0])["document"]
                stored["html"] = str(original.get("html", "")) + html
                stored["text"] = str(original.get("text", "")) + text
                stored["doc_id"] = doc_id = document_digest(str(stored["html"]))
            self.store.put_document(doc_id, stored)
            if target is not None:
                target_id, invoice_key = target
                self.store.put_document(
                    target_id, {**stored, "doc_id": target_id, "invoice_key": invoice_key}
                )
        return {
            "doc_id": f"document:{doc_id}",
            "queued_for": "inbox",
            "replaces": f"document:{target[0]}" if target else None,
            "invoice_key": target[1] if target else None,
        }

    def _next_inbox_document(self) -> tuple[str, str] | None:
        if self.dsn is None:
            return None
        with psycopg.connect(self.dsn, autocommit=True) as connection:
            row = connection.execute(
                "SELECT payload->>'invoice_key' FROM public.queue_items "
                "WHERE queue_name = %s AND NOT claimed ORDER BY enqueue_seq, item_id LIMIT 1",
                (INBOX_QUEUE,),
            ).fetchone()
            if row is None or row[0] is None:
                return None
            record = connection.execute(
                "SELECT value_json->>'document_id' FROM public.versions "
                "WHERE record_key = %s AND status = 'live'",
                (row[0],),
            ).fetchone()
        return (str(record[0]), str(row[0])) if record and record[0] else None

    # ----- baseline and reset ----------------------------------------------------------------

    def ensure_baseline(self, head_seq: int) -> bool:
        """Snapshot the store once, when the gateway starts on an empty ledger."""
        if self.dsn is None or self.has_baseline:
            return self.has_baseline
        if head_seq != 0:
            logger.warning("no baseline: the ledger already holds %d events", head_seq)
            return False
        with psycopg.connect(self.dsn, autocommit=False) as connection:
            connection.execute("DELETE FROM public.rb_baseline")
            connection.execute(
                "INSERT INTO public.rb_baseline (kind, key, value) "
                "SELECT 'version', record_key, jsonb_build_object('version', version_id) "
                "FROM public.versions WHERE status = 'live' AND value_json IS NOT NULL"
            )
            connection.execute(
                "INSERT INTO public.rb_baseline (kind, key, value) "
                "SELECT 'doc', doc_id, jsonb_build_object('hash', doc_hash) "
                "FROM public.store_documents"
            )
            connection.execute(
                "INSERT INTO public.rb_baseline (kind, key, value) "
                "SELECT 'queue', item_id, jsonb_build_object('queue', queue_name, 'payload', "
                "payload, 'seq', enqueue_seq) FROM public.queue_items"
            )
            connection.commit()
            logger.info("baseline snapshot taken: %d records", self._count(connection, "version"))
        self.has_baseline = True
        return True

    def reset(self, head_seq: int) -> dict[str, Any]:
        if self.dsn is None or not self.has_baseline:
            raise NoBaseline(
                "there is no baseline snapshot: it needs PostgreSQL and a ledger that was empty "
                "when the gateway first started"
            )
        restored = tombstoned = failed = 0
        with psycopg.connect(self.dsn, autocommit=True) as connection:
            wanted = {
                key: str(value["version"])
                for key, value in connection.execute(
                    "SELECT key, value FROM public.rb_baseline WHERE kind = 'version'"
                )
            }
            live: dict[str, str] = {
                str(key): str(version)
                for key, version in connection.execute(
                    "SELECT record_key, version_id FROM public.versions WHERE status = 'live'"
                )
            }
        with self.store.collect():
            for key in sorted(set(wanted) | set(live)):
                source = wanted.get(key)
                if live.get(key) == source:
                    continue
                current = self.store.live_version(key)
                if current is None or current == source:
                    continue
                try:
                    self.store.restore(key, current, source)
                    restored, tombstoned = restored + bool(source), tombstoned + (not source)
                except StoreError as error:
                    failed += 1
                    logger.warning("reset: %s not restored: %s", key, error)
        with psycopg.connect(self.dsn, autocommit=False) as connection:
            connection.execute(
                "UPDATE public.store_documents s SET doc_hash = b.value->>'hash' "
                "FROM public.rb_baseline b WHERE b.kind = 'doc' AND b.key = s.doc_id"
            )
            connection.execute(
                "DELETE FROM public.store_documents s WHERE NOT EXISTS "
                "(SELECT 1 FROM public.rb_baseline b WHERE b.kind = 'doc' AND b.key = s.doc_id)"
            )
            connection.execute(
                "DELETE FROM public.queue_items q WHERE NOT EXISTS "
                "(SELECT 1 FROM public.rb_baseline b WHERE b.kind = 'queue' AND b.key = q.item_id)"
            )
            connection.execute(
                "UPDATE public.queue_items SET claimed = FALSE, claimed_seq = NULL, outcome = NULL"
            )
            connection.execute(
                "INSERT INTO public.rb_baseline (kind, key, value) VALUES ('meta', 'floor', %s) "
                "ON CONFLICT (kind, key) DO UPDATE SET value = EXCLUDED.value",
                (Jsonb({"seq": head_seq}),),
            )
            connection.commit()
            queues = self._count(connection, "queue")
        self.floor = head_seq
        return {
            "records_restored": restored,
            "records_tombstoned": tombstoned,
            "records_failed": failed,
            "queue_items": queues,
            "floor_seq": head_seq,
        }


def attach_admin(gateway: Gateway, dsn: str | None, store: Store | None = None) -> StoreAdmin:
    """Give the control API its store side, take the baseline snapshot once, list the agents.

    With a DSN the store is PostgreSQL's and the baseline lives in the database; tests pass a
    `store` of their own. `RB_KNOWN_AGENTS` (`id:role,...`) names the agents `GET /agents` lists
    before they have asked for a token.
    """
    if store is None:
        if dsn is None:
            raise ValueError("attach_admin needs a DSN or a store")
        store = PostgresStore(dsn, install_schema=False)
    admin = StoreAdmin(store, dsn)
    head = gateway.core.ledger.head
    admin.ensure_baseline(head.seq if head else 0)
    gateway.control_api.ops.admin = admin
    register_known_agents(gateway.core, os.environ.get("RB_KNOWN_AGENTS"))
    return admin
