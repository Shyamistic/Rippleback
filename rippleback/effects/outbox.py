"""Durable effect outbox with injectable hold-window time."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol, cast

import rfc8785

from .clock import Clock, SystemClock, as_utc, format_timestamp, parse_timestamp
from .holds import HoldPolicy

EffectClass = Literal["none", "idempotent", "reversible", "compensable", "irreversible"]
EffectState = Literal["held", "released", "executed", "cancelled", "compensated", "open"]


class EffectError(Exception):
    """Base class for outbox errors."""


class EffectValidationError(EffectError):
    """An effect request is invalid."""


class EffectNotFoundError(EffectError):
    """The requested effect does not exist."""


class EffectConflictError(EffectError):
    """The effect or idempotency key conflicts with existing state."""


class EffectDispatchError(EffectError):
    """The external sink could not execute an effect."""


class BankSink(Protocol):
    """Bank operations used by the outbox."""

    def payout(
        self,
        vendor_account: str,
        amount_minor: int,
        currency: str,
        idempotency_key: str,
    ) -> Mapping[str, object]:
        """Settle a payout."""

    def transfer(
        self,
        from_account: str,
        to_account: str,
        amount_minor: int,
        idempotency_key: str,
        currency: str,
    ) -> Mapping[str, object]:
        """Settle a compensable transfer."""

    def reverse_transfer(self, transfer_ref: str, idempotency_key: str) -> Mapping[str, object]:
        """Settle a reversal transfer."""

    def refund(
        self,
        payment_ref: str,
        amount_minor: int,
        idempotency_key: str,
        currency: str,
    ) -> Mapping[str, object]:
        """Refund a payment."""


class MailSink(Protocol):
    """Mail operation used by the outbox."""

    def send(self, to: str, subject: str, body: str) -> str:
        """Deliver a message and return its provider reference."""


@dataclass(frozen=True)
class Effect:
    """An effect request accepted by the outbox."""

    kind: str
    payload: Mapping[str, object]
    idempotency_key: str
    effect_class: EffectClass = "irreversible"
    hold_for: timedelta | None = None
    effect_id: str | None = None


@dataclass(frozen=True)
class EffectRecord:
    """Current durable state of one submitted effect."""

    effect_id: str
    kind: str
    effect_class: EffectClass
    idempotency_key: str
    payload: dict[str, object]
    state: EffectState
    hold_until: datetime | None
    created_at: datetime
    released_at: datetime | None = None
    external_ref: str | None = None
    compensation_ref: str | None = None
    error: str | None = None

    @property
    def held(self) -> bool:
        return self.state == "held"

    @property
    def cancelled(self) -> bool:
        return self.state == "cancelled"

    @property
    def released(self) -> bool:
        return self.state in {"released", "executed"}

    def as_dict(self) -> dict[str, object]:
        return {
            "effect_id": self.effect_id,
            "kind": self.kind,
            "class": self.effect_class,
            "idempotency_key": self.idempotency_key,
            "payload": self.payload,
            "state": self.state,
            "hold_until": format_timestamp(self.hold_until) if self.hold_until else None,
            "created_at": format_timestamp(self.created_at),
            "released_at": format_timestamp(self.released_at) if self.released_at else None,
            "external_ref": self.external_ref,
            "compensation_ref": self.compensation_ref,
            "error": self.error,
        }


@dataclass(frozen=True)
class Reconciliation:
    """Comparison between bank statement references and outbox bank effects."""

    matches: bool
    expected_references: tuple[str, ...]
    statement_references: tuple[str, ...]
    missing_references: tuple[str, ...]
    unexpected_references: tuple[str, ...]


class Outbox:
    """SQLite-backed outbox that releases effects only after their hold expires."""

    _VALID_CLASSES: frozenset[str] = frozenset(
        {"none", "idempotent", "reversible", "compensable", "irreversible"}
    )
    _MONEY_KINDS: frozenset[str] = frozenset({"bank.payout", "bank.transfer", "bank.refund"})

    def __init__(
        self,
        db_path: str = ":memory:",
        clock: Clock | None = None,
        bank: BankSink | None = None,
        mail: MailSink | None = None,
        holds: Mapping[str, timedelta] | None = None,
        hold_policy: HoldPolicy | None = None,
        release_gate: Callable[[EffectRecord], bool] | None = None,
    ) -> None:
        self._connection = sqlite3.connect(str(db_path), check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._clock = clock or SystemClock()
        self._bank = bank
        self._mail = mail
        self._holds = dict(holds or {})
        self._policy = hold_policy or HoldPolicy()
        self._release_gate = release_gate
        self._lock = threading.RLock()
        self._create_schema()

    @property
    def hold_policy(self) -> HoldPolicy:
        """The per-class hold windows this outbox applies when a submission gives no hold."""
        return self._policy

    def close(self) -> None:
        """Close the outbox SQLite connection."""

        with self._lock:
            self._connection.close()

    def __enter__(self) -> Outbox:
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self.close()

    def submit(
        self,
        effect: Effect | None = None,
        *,
        kind: str | None = None,
        payload: Mapping[str, object] | None = None,
        idempotency_key: str | None = None,
        effect_class: EffectClass = "irreversible",
        hold_for: timedelta | None = None,
        effect_id: str | None = None,
    ) -> str:
        """Accept an effect once and return its durable effect id."""

        return self.submit_record(
            effect,
            kind=kind,
            payload=payload,
            idempotency_key=idempotency_key,
            effect_class=effect_class,
            hold_for=hold_for,
            effect_id=effect_id,
        ).effect_id

    def submit_record(
        self,
        effect: Effect | None = None,
        *,
        kind: str | None = None,
        payload: Mapping[str, object] | None = None,
        idempotency_key: str | None = None,
        effect_class: EffectClass = "irreversible",
        hold_for: timedelta | None = None,
        effect_id: str | None = None,
    ) -> EffectRecord:
        """Accept an effect once and return its durable record.

        Callers may pass an ``Effect`` or the keyword fields directly. A repeated idempotency key
        returns the original record without contacting an external sink.
        """

        if effect is not None:
            if (
                any(
                    value is not None
                    for value in (kind, payload, idempotency_key, hold_for, effect_id)
                )
                or effect_class != "irreversible"
            ):
                raise EffectValidationError("pass either an Effect or keyword fields, not both")
            request = effect
        else:
            if kind is None or payload is None or idempotency_key is None:
                raise EffectValidationError("kind, payload and idempotency_key are required")
            request = Effect(
                kind=kind,
                payload=payload,
                idempotency_key=idempotency_key,
                effect_class=effect_class,
                hold_for=hold_for,
                effect_id=effect_id,
            )
        self._validate_effect(request)
        payload_json = self._json(request.payload)
        now = as_utc(self._clock.now())
        duration = request.hold_for
        if duration is None:
            duration = self._holds.get(request.kind)
        if duration is None:
            duration = self._policy.window_for(request.kind, request.effect_class)
        if duration < timedelta(0):
            raise EffectValidationError("hold_for must not be negative")
        hold_until = now + duration
        with self._lock:
            existing = self._connection.execute(
                "SELECT * FROM effects WHERE idempotency_key = ?", (request.idempotency_key,)
            ).fetchone()
            if existing is not None:
                existing_record = self._row_to_record(existing)
                if (
                    existing_record.kind != request.kind
                    or self._json(existing_record.payload) != payload_json
                ):
                    raise EffectConflictError("idempotency key was already used for another effect")
                return existing_record
            selected_id = request.effect_id or f"effect_{uuid.uuid4().hex}"
            if not selected_id.strip():
                raise EffectValidationError("effect_id must not be empty")
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                self._connection.execute(
                    """
                    INSERT INTO effects
                        (effect_id, kind, effect_class, idempotency_key, payload_json, state,
                         hold_until, created_at, released_at, external_ref, error)
                    VALUES (?, ?, ?, ?, ?, 'held', ?, ?, NULL, NULL, NULL)
                    """,
                    (
                        selected_id,
                        request.kind,
                        request.effect_class,
                        request.idempotency_key,
                        payload_json,
                        format_timestamp(hold_until),
                        format_timestamp(now),
                    ),
                )
                self._append_event(
                    selected_id,
                    "effect_submit",
                    {"hold_until": format_timestamp(hold_until)},
                    now,
                )
                self._connection.commit()
            except sqlite3.IntegrityError as error:
                self._connection.rollback()
                if "effect_id" in str(error):
                    raise EffectConflictError("effect_id already exists") from error
                raise EffectConflictError("idempotency key was already used") from error
            except sqlite3.Error as error:
                self._connection.rollback()
                raise EffectError("could not persist effect") from error
            row = self._connection.execute(
                "SELECT * FROM effects WHERE effect_id = ?", (selected_id,)
            ).fetchone()
            if row is None:
                raise EffectError("effect disappeared after submission")
            return self._row_to_record(row)

    def submit_effect(self, effect: Effect) -> EffectRecord:
        """Explicit record-returning alias for callers that need submission metadata."""

        return self.submit_record(effect)

    def get(self, effect_id: str) -> EffectRecord:
        """Return one effect record."""

        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM effects WHERE effect_id = ?", (effect_id,)
            ).fetchone()
        if row is None:
            raise EffectNotFoundError(f"effect not found: {effect_id}")
        return self._row_to_record(row)

    def pending(self) -> list[EffectRecord]:
        """Return held effects in submission order."""

        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM effects WHERE state = 'held' ORDER BY created_at, effect_id"
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def release_due(self, gate: Callable[[EffectRecord], bool] | None = None) -> list[EffectRecord]:
        """Release every held effect whose hold window has expired. `gate` is one more check for
        this call alone: the gateway passes it the effects its fence holds."""

        now = as_utc(self._clock.now())
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM effects
                WHERE state = 'held' AND hold_until <= ?
                ORDER BY hold_until, created_at, effect_id
                """,
                (format_timestamp(now),),
            ).fetchall()
            effect_ids = [str(row["effect_id"]) for row in rows]
        released: list[EffectRecord] = []
        for effect_id in effect_ids:
            # The release gate is rule 3 of the fence: an effect in the damage set waits for
            # repair to cancel, compensate or open-item it.
            current = self.get(effect_id)
            if self._release_gate is not None and not self._release_gate(current):
                continue
            if gate is not None and not gate(current):
                continue
            released.append(self._dispatch(effect_id, now))
        return released

    def cancel(self, effect_id: str) -> EffectRecord:
        """Cancel a held effect before it can reach an external sink."""

        now = as_utc(self._clock.now())
        with self._lock:
            record = self.get(effect_id)
            if record.state == "cancelled":
                return record
            if record.state != "held":
                raise EffectConflictError(f"effect {effect_id} is already {record.state}")
            self._transition(effect_id, "cancelled", now, {"outcome": "cancelled"})
            return self.get(effect_id)

    def compensate(self, effect_id: str, idempotency_key: str | None = None) -> EffectRecord:
        """Reverse an executed compensable bank transfer exactly once."""

        now = as_utc(self._clock.now())
        with self._lock:
            record = self.get(effect_id)
            if record.state == "compensated":
                return record
            is_transfer = record.effect_class == "compensable" and record.kind == "bank.transfer"
            # A settled payout is irreversible by class, but the bank takes a refund request for
            # it (tools.md section 6): the same path, with the refund wire call.
            is_payout = record.kind == "bank.payout"
            if not (is_transfer or is_payout):
                raise EffectConflictError(
                    f"effect {effect_id} is not a compensable bank transfer or a payout"
                )
            if record.state != "executed":
                raise EffectConflictError(f"effect {effect_id} is {record.state}, not executed")
            if record.external_ref is None:
                raise EffectConflictError(f"effect {effect_id} has no bank reference")
            if self._bank is None:
                raise EffectDispatchError("bank sink is not configured")
            reversal_key = idempotency_key or f"{record.idempotency_key}:reversal"
            if not reversal_key.strip():
                raise EffectValidationError("idempotency_key is required")
            try:
                if is_payout:
                    response = self._bank.refund(
                        record.external_ref,
                        self._integer(record.payload, "amount_minor"),
                        reversal_key,
                        self._string(record.payload, "currency"),
                    )
                    compensation_ref = self._response_reference(
                        response, ("refund_ref", "reference")
                    )
                else:
                    response = self._bank.reverse_transfer(record.external_ref, reversal_key)
                    compensation_ref = self._response_reference(
                        response, ("reversal_ref", "transfer_ref", "reference")
                    )
            except EffectError:
                raise
            except Exception as error:
                raise EffectDispatchError(str(error)) from error
            self._connection.execute(
                """
                UPDATE effects
                SET state = 'compensated', released_at = ?, compensation_ref = ?, error = NULL
                WHERE effect_id = ?
                """,
                (format_timestamp(now), compensation_ref, effect_id),
            )
            self._append_event(
                effect_id,
                "effect_compensate",
                {
                    "outcome": "reversed",
                    "external_ref": record.external_ref,
                    "compensation_ref": compensation_ref,
                },
                now,
            )
            self._connection.commit()
            return self.get(effect_id)

    def outbox_log(self) -> list[dict[str, object]]:
        """Export the append-only outbox operation log."""

        with self._lock:
            rows = self._connection.execute(
                """
                SELECT seq, effect_id, event, at, detail_json
                FROM outbox_log ORDER BY seq
                """
            ).fetchall()
        return [
            {
                "seq": int(row["seq"]),
                "effect_id": str(row["effect_id"]),
                "event": str(row["event"]),
                "at": str(row["at"]),
                "detail": cast(dict[str, object], json.loads(str(row["detail_json"]))),
            }
            for row in rows
        ]

    def export_log(self) -> list[dict[str, object]]:
        """Alias used by receipt and statement reconciliation code."""

        return self.outbox_log()

    def reconcile_statement(self, statement: Mapping[str, object]) -> Reconciliation:
        """Check that settled bank references in the statement match released bank effects."""

        entries = statement.get("entries")
        if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
            raise EffectValidationError("statement.entries must be a list")
        statement_refs: list[str] = []
        for entry in entries:
            if not isinstance(entry, Mapping):
                raise EffectValidationError("statement entries must be objects")
            reference = entry.get("reference")
            if isinstance(reference, str):
                statement_refs.append(reference)
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT external_ref, compensation_ref FROM effects
                WHERE kind IN ('bank.payout', 'bank.refund', 'bank.transfer')
                  AND state IN ('executed', 'compensated')
                  AND (external_ref IS NOT NULL OR compensation_ref IS NOT NULL)
                ORDER BY effect_id
                """
            ).fetchall()
        expected: list[str] = []
        for row in rows:
            for column in ("external_ref", "compensation_ref"):
                value = row[column]
                if value is not None:
                    expected.append(str(value))
        expected_set = set(expected)
        statement_set = set(statement_refs)
        missing = tuple(sorted(expected_set - statement_set))
        unexpected = tuple(sorted(statement_set - expected_set))
        return Reconciliation(
            matches=not missing and not unexpected,
            expected_references=tuple(sorted(expected_set)),
            statement_references=tuple(sorted(statement_set)),
            missing_references=missing,
            unexpected_references=unexpected,
        )

    def _dispatch(self, effect_id: str, now: datetime) -> EffectRecord:
        with self._lock:
            record = self.get(effect_id)
            if record.state != "held":
                return record
            try:
                external_ref = self._call_sink(record)
            except EffectError as error:
                return self._mark_open(effect_id, now, str(error))
            except Exception as error:  # external adapters are third-party boundaries
                return self._mark_open(effect_id, now, str(error))
            self._connection.execute(
                """
                UPDATE effects
                SET state = 'executed', released_at = ?, external_ref = ?, error = NULL
                WHERE effect_id = ?
                """,
                (format_timestamp(now), external_ref, effect_id),
            )
            self._append_event(
                effect_id,
                "effect_release",
                {"outcome": "executed", "external_ref": external_ref},
                now,
            )
            self._connection.commit()
            return self.get(effect_id)

    def _call_sink(self, record: EffectRecord) -> str | None:
        payload = record.payload
        if record.kind == "bank.payout":
            if self._bank is None:
                raise EffectDispatchError("bank sink is not configured")
            response = self._bank.payout(
                self._string(payload, "vendor_account"),
                self._integer(payload, "amount_minor"),
                self._string(payload, "currency"),
                record.idempotency_key,
            )
            return self._response_reference(response, ("payment_ref", "reference"))
        if record.kind == "bank.transfer":
            if self._bank is None:
                raise EffectDispatchError("bank sink is not configured")
            response = self._bank.transfer(
                self._first_string(payload, ("from", "from_account")),
                self._first_string(payload, ("to", "to_account")),
                self._first_integer(payload, ("amount", "amount_minor")),
                record.idempotency_key,
                self._string(payload, "currency"),
            )
            return self._response_reference(response, ("transfer_ref", "reference"))
        if record.kind == "bank.refund":
            if self._bank is None:
                raise EffectDispatchError("bank sink is not configured")
            response = self._bank.refund(
                self._string(payload, "payment_ref"),
                self._integer(payload, "amount_minor"),
                record.idempotency_key,
                self._string(payload, "currency"),
            )
            return self._response_reference(response, ("refund_ref", "reference"))
        if record.kind == "mail.send":
            if self._mail is None:
                raise EffectDispatchError("mail sink is not configured")
            return self._mail.send(
                self._string(payload, "to"),
                self._string(payload, "subject"),
                self._string(payload, "body"),
            )
        if record.kind == "report.publish":
            # The report feed has no system behind it: publishing is the release.
            return f"report-ref:{record.effect_id}"
        if record.effect_class == "none":
            return None
        raise EffectDispatchError(f"no sink is registered for {record.kind}")

    def _mark_open(self, effect_id: str, now: datetime, error: str) -> EffectRecord:
        with self._lock:
            self._connection.execute(
                "UPDATE effects SET state = 'open', released_at = ?, error = ? WHERE effect_id = ?",
                (format_timestamp(now), error, effect_id),
            )
            self._append_event(
                effect_id,
                "effect_release",
                {"outcome": "failed", "detail": error},
                now,
            )
            self._connection.commit()
            return self.get(effect_id)

    def _transition(
        self,
        effect_id: str,
        state: EffectState,
        now: datetime,
        detail: Mapping[str, object],
    ) -> None:
        self._connection.execute(
            "UPDATE effects SET state = ? WHERE effect_id = ?",
            (state, effect_id),
        )
        self._append_event(effect_id, f"effect_{state}", detail, now)
        self._connection.commit()

    def _append_event(
        self,
        effect_id: str,
        event: str,
        detail: Mapping[str, object],
        at: datetime,
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO outbox_log (effect_id, event, at, detail_json)
            VALUES (?, ?, ?, ?)
            """,
            (effect_id, event, format_timestamp(at), self._json(detail)),
        )

    def _create_schema(self) -> None:
        with self._lock:
            self._connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS effects (
                    effect_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    effect_class TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    payload_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    hold_until TEXT,
                    created_at TEXT NOT NULL,
                    released_at TEXT,
                    external_ref TEXT,
                    compensation_ref TEXT,
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS outbox_log (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    effect_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    at TEXT NOT NULL,
                    detail_json TEXT NOT NULL
                );
                """
            )

    @classmethod
    def _validate_effect(cls, effect: Effect) -> None:
        if not effect.kind.strip():
            raise EffectValidationError("kind is required")
        if not effect.idempotency_key.strip():
            raise EffectValidationError("idempotency_key is required")
        if effect.effect_class not in cls._VALID_CLASSES:
            raise EffectValidationError(f"unknown effect class: {effect.effect_class}")
        if not isinstance(effect.payload, Mapping):
            raise EffectValidationError("payload must be an object")
        if effect.kind in cls._MONEY_KINDS:
            currency = effect.payload.get("currency")
            if (
                not isinstance(currency, str)
                or len(currency) != 3
                or not currency.isalpha()
                or currency.upper() != currency
            ):
                raise EffectValidationError("payload.currency must be a three-letter ISO code")

    @staticmethod
    def _json(value: Mapping[str, object]) -> str:
        try:
            return rfc8785.dumps(cast(Any, value)).decode("utf-8")
        except (TypeError, ValueError) as error:
            raise EffectValidationError("effect payload must be JSON serializable") from error

    @classmethod
    def _row_to_record(cls, row: sqlite3.Row) -> EffectRecord:
        effect_class = str(row["effect_class"])
        if effect_class not in cls._VALID_CLASSES:
            raise EffectError(f"invalid persisted effect class: {effect_class}")
        state = str(row["state"])
        valid_states = {"held", "released", "executed", "cancelled", "compensated", "open"}
        if state not in valid_states:
            raise EffectError(f"invalid persisted effect state: {state}")
        return EffectRecord(
            effect_id=str(row["effect_id"]),
            kind=str(row["kind"]),
            effect_class=cast(EffectClass, effect_class),
            idempotency_key=str(row["idempotency_key"]),
            payload=cast(dict[str, object], json.loads(str(row["payload_json"]))),
            state=cast(EffectState, state),
            hold_until=(parse_timestamp(str(row["hold_until"])) if row["hold_until"] else None),
            created_at=parse_timestamp(str(row["created_at"])),
            released_at=(parse_timestamp(str(row["released_at"])) if row["released_at"] else None),
            external_ref=(str(row["external_ref"]) if row["external_ref"] else None),
            compensation_ref=(str(row["compensation_ref"]) if row["compensation_ref"] else None),
            error=(str(row["error"]) if row["error"] else None),
        )

    @staticmethod
    def _string(payload: Mapping[str, object], name: str) -> str:
        value = payload.get(name)
        if not isinstance(value, str) or not value.strip():
            raise EffectValidationError(f"payload.{name} is required")
        return value

    @classmethod
    def _first_string(cls, payload: Mapping[str, object], names: tuple[str, ...]) -> str:
        for name in names:
            if name in payload:
                return cls._string(payload, name)
        raise EffectValidationError(f"payload.{names[0]} is required")

    @classmethod
    def _first_integer(cls, payload: Mapping[str, object], names: tuple[str, ...]) -> int:
        for name in names:
            if name in payload:
                return cls._integer(payload, name)
        raise EffectValidationError(f"payload.{names[0]} must be an integer")

    @staticmethod
    def _integer(payload: Mapping[str, object], name: str) -> int:
        value = payload.get(name)
        if isinstance(value, bool) or not isinstance(value, int):
            raise EffectValidationError(f"payload.{name} must be an integer")
        return value

    @staticmethod
    def _response_reference(response: Mapping[str, object], names: tuple[str, ...]) -> str:
        for name in names:
            value = response.get(name)
            if isinstance(value, str) and value:
                return value
        raise EffectDispatchError("bank response did not include an external reference")
