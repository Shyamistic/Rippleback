"""SQLite-backed mock bank and its small HTTP-facing domain API."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import rfc8785

from .clock import Clock, SystemClock, format_timestamp


class BankError(Exception):
    """Base class for errors returned by the mock bank."""


class BankValidationError(BankError):
    """The request is not valid."""


class BankNotFoundError(BankError):
    """The requested bank object does not exist."""


class BankConflictError(BankError):
    """The request conflicts with an existing bank state or idempotency key."""


@dataclass(frozen=True)
class BankResponse:
    """A bank operation response together with its HTTP-style status."""

    status_code: int
    body: dict[str, Any]


@dataclass(frozen=True)
class StatementEntry:
    """One settled movement in the bank statement."""

    entry_id: str
    entry_type: str
    reference: str
    account: str
    amount_minor: int
    currency: str
    created_at: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "entry_type": self.entry_type,
            "reference": self.reference,
            "account": self.account,
            "amount_minor": self.amount_minor,
            "currency": self.currency,
            "created_at": self.created_at,
        }


class MockBank:
    """A deterministic-enough bank double with durable SQLite operation records.

    The bank deliberately keeps its database separate from the gateway and outbox. Every mutating
    request is protected by a unique idempotency key and every request is copied to ``bank_log``.
    ``:memory:`` is useful for unit tests; a file path is used by the Docker service.
    """

    def __init__(self, db_path: str | Path = ":memory:", clock: Clock | None = None) -> None:
        self._connection = sqlite3.connect(str(db_path), check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._clock = clock or SystemClock()
        self._lock = threading.RLock()
        self._create_schema()

    def close(self) -> None:
        """Close the bank's SQLite connection."""

        with self._lock:
            self._connection.close()

    def __enter__(self) -> MockBank:
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self.close()

    def authorize(
        self,
        vendor_account: str,
        amount_minor: int,
        currency: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Authorize a payment without settling it."""

        self._validate_payment(vendor_account, amount_minor, currency)
        request = {
            "vendor_account": vendor_account,
            "amount_minor": amount_minor,
            "currency": currency.upper(),
        }

        def action() -> dict[str, Any]:
            authorization_id = self._new_id("auth")
            created_at = format_timestamp(self._clock.now())
            self._connection.execute(
                """
                INSERT INTO authorizations
                    (authorization_id, vendor_account, amount_minor, currency, state, created_at)
                VALUES (?, ?, ?, ?, 'authorized', ?)
                """,
                (
                    authorization_id,
                    vendor_account,
                    amount_minor,
                    currency.upper(),
                    created_at,
                ),
            )
            return {
                "authorization_id": authorization_id,
                "vendor_account": vendor_account,
                "amount_minor": amount_minor,
                "currency": currency.upper(),
                "status": "authorized",
                "created_at": created_at,
            }

        return self._idempotent("authorize", idempotency_key, request, action).body

    def capture(self, authorization_id: str, idempotency_key: str) -> dict[str, Any]:
        """Capture an authorization and create exactly one payment."""

        self._validate_key(idempotency_key)
        request = {"authorization_id": authorization_id}

        def action() -> dict[str, Any]:
            row = self._fetch_one(
                "SELECT * FROM authorizations WHERE authorization_id = ?", (authorization_id,)
            )
            if row is None:
                raise BankNotFoundError(f"authorization not found: {authorization_id}")
            if row["state"] != "authorized":
                raise BankConflictError(
                    f"authorization {authorization_id} is {row['state']}, not authorized"
                )
            payment_ref = self._new_id("pay")
            created_at = format_timestamp(self._clock.now())
            self._connection.execute(
                """
                UPDATE authorizations
                SET state = 'captured', payment_ref = ?
                WHERE authorization_id = ?
                """,
                (payment_ref, authorization_id),
            )
            self._connection.execute(
                """
                INSERT INTO payments
                    (payment_ref, authorization_id, vendor_account, amount_minor, currency,
                     state, refunded_minor, created_at)
                VALUES (?, ?, ?, ?, ?, 'captured', 0, ?)
                """,
                (
                    payment_ref,
                    authorization_id,
                    row["vendor_account"],
                    row["amount_minor"],
                    row["currency"],
                    created_at,
                ),
            )
            return {
                "payment_ref": payment_ref,
                "authorization_id": authorization_id,
                "vendor_account": row["vendor_account"],
                "amount_minor": row["amount_minor"],
                "currency": row["currency"],
                "status": "captured",
                "created_at": created_at,
            }

        return self._idempotent("capture", idempotency_key, request, action).body

    def payout(
        self,
        vendor_account: str,
        amount_minor: int,
        currency: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Authorize and capture one payout using a stable idempotency key."""

        self._validate_key(idempotency_key)
        authorization = self.authorize(
            vendor_account,
            amount_minor,
            currency,
            f"{idempotency_key}:authorize",
        )
        return self.capture(
            cast(str, authorization["authorization_id"]),
            f"{idempotency_key}:capture",
        )

    def transfer(
        self,
        from_account: str,
        to_account: str,
        amount_minor: int,
        idempotency_key: str,
        currency: str,
    ) -> dict[str, Any]:
        """Settle one account transfer protected by an idempotency key.

        ``currency`` is required and has no default (contracts/tools.md section 6.1).
        """

        self._validate_transfer(from_account, to_account, amount_minor, currency)
        request = {
            "from": from_account,
            "to": to_account,
            "amount": amount_minor,
            "currency": currency,
        }

        def action() -> dict[str, Any]:
            transfer_ref = self._new_id("transfer")
            created_at = format_timestamp(self._clock.now())
            self._connection.execute(
                """
                INSERT INTO transfers
                    (transfer_ref, from_account, to_account, amount_minor, currency, state,
                     reverse_of, reversal_ref, created_at)
                VALUES (?, ?, ?, ?, ?, 'settled', NULL, NULL, ?)
                """,
                (transfer_ref, from_account, to_account, amount_minor, currency, created_at),
            )
            return {
                "transfer_ref": transfer_ref,
                "from": from_account,
                "to": to_account,
                "amount": amount_minor,
                "currency": currency,
                "status": "settled",
                "created_at": created_at,
            }

        return self._idempotent("transfer", idempotency_key, request, action).body

    def reverse_transfer(self, transfer_ref: str, idempotency_key: str) -> dict[str, Any]:
        """Settle the compensating transfer for one previously settled transfer."""

        self._validate_key(idempotency_key)
        request = {"transfer_ref": transfer_ref}

        def action() -> dict[str, Any]:
            original = self._fetch_one(
                "SELECT * FROM transfers WHERE transfer_ref = ?", (transfer_ref,)
            )
            if original is None:
                raise BankNotFoundError(f"transfer not found: {transfer_ref}")
            if original["reverse_of"] is not None:
                raise BankConflictError("a reversal transfer cannot itself be reversed")
            if original["state"] != "settled":
                raise BankConflictError(f"transfer {transfer_ref} is {original['state']}")
            reversal_ref = self._new_id("reversal")
            created_at = format_timestamp(self._clock.now())
            self._connection.execute(
                """
                INSERT INTO transfers
                    (transfer_ref, from_account, to_account, amount_minor, currency, state,
                     reverse_of, reversal_ref, created_at)
                VALUES (?, ?, ?, ?, ?, 'settled', ?, NULL, ?)
                """,
                (
                    reversal_ref,
                    original["to_account"],
                    original["from_account"],
                    original["amount_minor"],
                    original["currency"],
                    transfer_ref,
                    created_at,
                ),
            )
            self._connection.execute(
                "UPDATE transfers SET state = 'reversed', reversal_ref = ? WHERE transfer_ref = ?",
                (reversal_ref, transfer_ref),
            )
            return {
                "reversal_ref": reversal_ref,
                "transfer_ref": transfer_ref,
                "from": original["to_account"],
                "to": original["from_account"],
                "amount": original["amount_minor"],
                "currency": original["currency"],
                "status": "reversed",
                "created_at": created_at,
            }

        return self._idempotent("reverse_transfer", idempotency_key, request, action).body

    def refund(
        self,
        payment_ref: str,
        amount_minor: int,
        idempotency_key: str,
        currency: str,
    ) -> dict[str, Any]:
        """Refund part or all of a captured payment, in the payment's currency (no default)."""

        if amount_minor <= 0:
            raise BankValidationError("amount_minor must be positive")
        self._validate_key(idempotency_key)
        self._validate_currency(currency)
        request = {
            "payment_ref": payment_ref,
            "amount_minor": amount_minor,
            "currency": currency,
        }

        def action() -> dict[str, Any]:
            row = self._fetch_one("SELECT * FROM payments WHERE payment_ref = ?", (payment_ref,))
            if row is None:
                raise BankNotFoundError(f"payment not found: {payment_ref}")
            if row["state"] != "captured":
                raise BankConflictError(f"payment {payment_ref} is {row['state']}")
            if currency != row["currency"]:
                raise BankValidationError("refund currency does not match payment currency")
            remaining = int(row["amount_minor"]) - int(row["refunded_minor"])
            if amount_minor > remaining:
                raise BankConflictError("refund exceeds the unsettled payment amount")
            refund_ref = self._new_id("refund")
            created_at = format_timestamp(self._clock.now())
            new_refunded = int(row["refunded_minor"]) + amount_minor
            new_state = "refunded" if new_refunded == int(row["amount_minor"]) else "captured"
            self._connection.execute(
                "UPDATE payments SET refunded_minor = ?, state = ? WHERE payment_ref = ?",
                (new_refunded, new_state, payment_ref),
            )
            self._connection.execute(
                """
                INSERT INTO refunds
                    (refund_ref, payment_ref, amount_minor, currency, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (refund_ref, payment_ref, amount_minor, row["currency"], created_at),
            )
            return {
                "refund_ref": refund_ref,
                "payment_ref": payment_ref,
                "amount_minor": amount_minor,
                "currency": row["currency"],
                "status": "refunded",
                "created_at": created_at,
            }

        return self._idempotent("refund", idempotency_key, request, action).body

    def cancel(self, authorization_id: str, idempotency_key: str) -> dict[str, Any]:
        """Cancel an authorization before capture."""

        self._validate_key(idempotency_key)
        request = {"authorization_id": authorization_id}

        def action() -> dict[str, Any]:
            row = self._fetch_one(
                "SELECT * FROM authorizations WHERE authorization_id = ?", (authorization_id,)
            )
            if row is None:
                raise BankNotFoundError(f"authorization not found: {authorization_id}")
            if row["state"] != "authorized":
                raise BankConflictError(
                    f"authorization {authorization_id} is {row['state']}, not authorized"
                )
            cancelled_at = format_timestamp(self._clock.now())
            self._connection.execute(
                "UPDATE authorizations SET state = 'cancelled' WHERE authorization_id = ?",
                (authorization_id,),
            )
            return {
                "authorization_id": authorization_id,
                "status": "cancelled",
                "cancelled_at": cancelled_at,
            }

        return self._idempotent("cancel", idempotency_key, request, action).body

    def status(self, reference: str) -> dict[str, Any]:
        """Return the state of an authorization, payment or refund."""

        with self._lock:
            transfer = self._fetch_one(
                "SELECT * FROM transfers WHERE transfer_ref = ?", (reference,)
            )
            if transfer is not None:
                return {
                    "reference": reference,
                    "kind": "transfer",
                    "transfer_ref": reference,
                    "from": transfer["from_account"],
                    "to": transfer["to_account"],
                    "amount": transfer["amount_minor"],
                    "currency": transfer["currency"],
                    "status": transfer["state"],
                    "reverse_of": transfer["reverse_of"],
                    "reversal_ref": transfer["reversal_ref"],
                }
            payment = self._fetch_one("SELECT * FROM payments WHERE payment_ref = ?", (reference,))
            if payment is not None:
                return {
                    "reference": reference,
                    "kind": "payment",
                    "payment_ref": reference,
                    "authorization_id": payment["authorization_id"],
                    "vendor_account": payment["vendor_account"],
                    "amount_minor": payment["amount_minor"],
                    "currency": payment["currency"],
                    "status": payment["state"],
                    "refunded_minor": payment["refunded_minor"],
                }
            authorization = self._fetch_one(
                "SELECT * FROM authorizations WHERE authorization_id = ?", (reference,)
            )
            if authorization is not None:
                return {
                    "reference": reference,
                    "kind": "authorization",
                    "authorization_id": reference,
                    "vendor_account": authorization["vendor_account"],
                    "amount_minor": authorization["amount_minor"],
                    "currency": authorization["currency"],
                    "status": authorization["state"],
                    "payment_ref": authorization["payment_ref"],
                }
            refund = self._fetch_one("SELECT * FROM refunds WHERE refund_ref = ?", (reference,))
            if refund is not None:
                return {
                    "reference": reference,
                    "kind": "refund",
                    "refund_ref": reference,
                    "payment_ref": refund["payment_ref"],
                    "amount_minor": refund["amount_minor"],
                    "currency": refund["currency"],
                    "status": "refunded",
                }
        raise BankNotFoundError(f"bank reference not found: {reference}")

    def statement(self) -> dict[str, Any]:
        """Export settled payments and refunds from the bank's own SQLite state.

        Each entry also carries the `idempotency_key` of the request that made it and, for a
        refund or a transfer reversal, `refund_of`, the entry it compensates (tools.md 6.1).
        """

        with self._lock:
            keyed = self._entry_keys()
            rows = self._connection.execute(
                """
                SELECT payment_ref AS entry_id, 'payment' AS entry_type, payment_ref AS reference,
                       vendor_account AS account, amount_minor, currency, created_at
                FROM payments
                WHERE state IN ('captured', 'refunded')
                UNION ALL
                SELECT refund_ref, 'refund', refund_ref, '' AS account,
                       -amount_minor, currency, created_at
                FROM refunds
                UNION ALL
                SELECT transfer_ref, CASE WHEN reverse_of IS NULL THEN 'transfer'
                                          ELSE 'transfer_reversal' END,
                       transfer_ref, from_account || '->' || to_account,
                       CASE WHEN reverse_of IS NULL THEN amount_minor ELSE -amount_minor END,
                       currency, created_at
                FROM transfers
                ORDER BY created_at, entry_id
                """
            ).fetchall()
            entries = [
                StatementEntry(
                    entry_id=str(row["entry_id"]),
                    entry_type=str(row["entry_type"]),
                    reference=str(row["reference"]),
                    account=str(row["account"]),
                    amount_minor=int(row["amount_minor"]),
                    currency=str(row["currency"]),
                    created_at=str(row["created_at"]),
                ).as_dict()
                | {
                    "idempotency_key": keyed.get(str(row["entry_id"]), ("", None))[0],
                    "refund_of": keyed.get(str(row["entry_id"]), ("", None))[1],
                }
                for row in rows
            ]
            balances: dict[str, int] = {}
            for entry in entries:
                currency = cast(str, entry["currency"])
                balances[currency] = balances.get(currency, 0) + cast(int, entry["amount_minor"])
            return {"entries": entries, "balances_minor": balances}

    def _entry_keys(self) -> dict[str, tuple[str, str | None]]:
        """Statement entry id to (idempotency key, compensated entry id), from the key table."""
        keyed: dict[str, tuple[str, str | None]] = {}
        rows = self._connection.execute(
            "SELECT idempotency_key, operation, response_json FROM idempotency "
            "WHERE operation IN ('capture', 'refund', 'transfer', 'reverse_transfer')"
        ).fetchall()
        for row in rows:
            body = cast(dict[str, Any], json.loads(str(row["response_json"])))
            key, operation = str(row["idempotency_key"]), str(row["operation"])
            if operation == "capture":  # payout() sends "<key>:capture" for the capture step
                keyed[str(body["payment_ref"])] = (key.removesuffix(":capture"), None)
            elif operation == "refund":
                keyed[str(body["refund_ref"])] = (key, str(body["payment_ref"]))
            elif operation == "transfer":
                keyed[str(body["transfer_ref"])] = (key, None)
            else:
                keyed[str(body["reversal_ref"])] = (key, str(body["transfer_ref"]))
        return keyed

    def export_statement(self, destination: str | Path | None = None) -> dict[str, Any]:
        """Return the statement and optionally write the exact JSON export to a file."""

        exported = self.statement()
        if destination is not None:
            Path(destination).write_text(
                json.dumps(exported, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        return exported

    def operation_log(self) -> list[dict[str, Any]]:
        """Return the bank's append-only request log for reconciliation and debugging."""

        with self._lock:
            rows = self._connection.execute(
                """
                SELECT log_id, created_at, operation, idempotency_key, request_json,
                       response_json, status_code
                FROM bank_log ORDER BY log_id
                """
            ).fetchall()
            return [
                {
                    "log_id": int(row["log_id"]),
                    "created_at": str(row["created_at"]),
                    "operation": str(row["operation"]),
                    "idempotency_key": str(row["idempotency_key"]),
                    "request": json.loads(str(row["request_json"])),
                    "response": json.loads(str(row["response_json"])),
                    "status_code": int(row["status_code"]),
                }
                for row in rows
            ]

    def _create_schema(self) -> None:
        with self._lock:
            self._connection.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS idempotency (
                    idempotency_key TEXT PRIMARY KEY,
                    operation TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    status_code INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS authorizations (
                    authorization_id TEXT PRIMARY KEY,
                    vendor_account TEXT NOT NULL,
                    amount_minor INTEGER NOT NULL,
                    currency TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payment_ref TEXT
                );
                CREATE TABLE IF NOT EXISTS payments (
                    payment_ref TEXT PRIMARY KEY,
                    authorization_id TEXT NOT NULL REFERENCES authorizations(authorization_id),
                    vendor_account TEXT NOT NULL,
                    amount_minor INTEGER NOT NULL,
                    currency TEXT NOT NULL,
                    state TEXT NOT NULL,
                    refunded_minor INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS transfers (
                    transfer_ref TEXT PRIMARY KEY,
                    from_account TEXT NOT NULL,
                    to_account TEXT NOT NULL,
                    amount_minor INTEGER NOT NULL,
                    currency TEXT NOT NULL,
                    state TEXT NOT NULL,
                    reverse_of TEXT REFERENCES transfers(transfer_ref),
                    reversal_ref TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS refunds (
                    refund_ref TEXT PRIMARY KEY,
                    payment_ref TEXT NOT NULL REFERENCES payments(payment_ref),
                    amount_minor INTEGER NOT NULL,
                    currency TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bank_log (
                    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    status_code INTEGER NOT NULL
                );
                """
            )

    def _idempotent(
        self,
        operation: str,
        idempotency_key: str,
        request: Mapping[str, Any],
        action: Callable[[], dict[str, Any]],
    ) -> BankResponse:
        self._validate_key(idempotency_key)
        request_json = self._canonical_json(request)
        request_hash = hashlib.sha256(request_json.encode("utf-8")).hexdigest()
        with self._lock:
            existing = self._fetch_one(
                "SELECT * FROM idempotency WHERE idempotency_key = ?", (idempotency_key,)
            )
            if existing is not None:
                if existing["operation"] != operation or existing["request_hash"] != request_hash:
                    raise BankConflictError("idempotency key was already used for another request")
                response_json = str(existing["response_json"])
                self._write_log(
                    operation,
                    idempotency_key,
                    request_json,
                    response_json,
                    int(existing["status_code"]),
                )
                self._connection.commit()
                return BankResponse(
                    status_code=int(existing["status_code"]),
                    body=cast(dict[str, Any], json.loads(response_json)),
                )
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                body = action()
                response_json = self._canonical_json(body)
                self._connection.execute(
                    """
                    INSERT INTO idempotency
                        (idempotency_key, operation, request_hash, response_json, status_code)
                    VALUES (?, ?, ?, ?, 200)
                    """,
                    (idempotency_key, operation, request_hash, response_json),
                )
                self._write_log(operation, idempotency_key, request_json, response_json, 200)
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return BankResponse(status_code=200, body=body)

    def _write_log(
        self,
        operation: str,
        idempotency_key: str,
        request_json: str,
        response_json: str,
        status_code: int,
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO bank_log
                (created_at, operation, idempotency_key, request_json, response_json, status_code)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                format_timestamp(self._clock.now()),
                operation,
                idempotency_key,
                request_json,
                response_json,
                status_code,
            ),
        )

    def _fetch_one(self, query: str, parameters: tuple[object, ...]) -> sqlite3.Row | None:
        result = self._connection.execute(query, parameters).fetchone()
        return cast(sqlite3.Row | None, result)

    @staticmethod
    def _canonical_json(value: Mapping[str, Any]) -> str:
        return rfc8785.dumps(value).decode("utf-8")

    @staticmethod
    def _new_id(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex}"

    @staticmethod
    def _validate_key(idempotency_key: str) -> None:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise BankValidationError("idempotency_key is required")
        if len(idempotency_key) > 256:
            raise BankValidationError("idempotency_key is too long")

    @classmethod
    def _validate_payment(cls, vendor_account: str, amount_minor: int, currency: str) -> None:
        cls._validate_key(vendor_account)
        if amount_minor <= 0:
            raise BankValidationError("amount_minor must be positive")
        cls._validate_currency(currency)

    @staticmethod
    def _validate_currency(currency: str) -> None:
        if (
            not isinstance(currency, str)
            or len(currency) != 3
            or not currency.isalpha()
            or currency.upper() != currency
        ):
            raise BankValidationError("currency must be a three-letter uppercase code")

    @classmethod
    def _validate_transfer(
        cls, from_account: str, to_account: str, amount_minor: int, currency: str
    ) -> None:
        cls._validate_payment(from_account, amount_minor, currency)
        cls._validate_key(to_account)
        if from_account == to_account:
            raise BankValidationError("from and to accounts must differ")
