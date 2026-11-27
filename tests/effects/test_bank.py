from __future__ import annotations

import pytest

from rippleback.effects import BankConflictError, BankValidationError, MockBank


def test_duplicate_idempotency_key_creates_one_payment() -> None:
    with MockBank() as bank:
        first = bank.payout("vendor-account-1", 1250, "USD", "pay-001")
        second = bank.payout("vendor-account-1", 1250, "USD", "pay-001")

        assert second == first
        statement = bank.statement()
        assert [entry["entry_type"] for entry in statement["entries"]] == ["payment"]
        assert statement["entries"][0]["amount_minor"] == 1250
        assert len(bank.operation_log()) == 4


def test_refund_after_capture_is_in_statement() -> None:
    with MockBank() as bank:
        authorization = bank.authorize("vendor-account-2", 5000, "USD", "auth-001")
        capture = bank.capture(authorization["authorization_id"], "capture-001")
        refund = bank.refund(capture["payment_ref"], 1200, "refund-001", "USD")

        assert refund["status"] == "refunded"
        assert bank.status(capture["payment_ref"])["refunded_minor"] == 1200
        entries = bank.statement()["entries"]
        assert [entry["amount_minor"] for entry in entries] == [5000, -1200]


def test_missing_and_reused_idempotency_keys_are_rejected() -> None:
    with MockBank() as bank:
        with pytest.raises(BankValidationError):
            bank.authorize("vendor-account-3", 100, "USD", "")
        authorization = bank.authorize("vendor-account-3", 100, "USD", "same-key")
        with pytest.raises(BankConflictError):
            bank.capture(authorization["authorization_id"], "same-key")

    with MockBank() as bank:
        first = bank.transfer("ledger", "reserve", 2400, "transfer-001", "INR")
        second = bank.transfer("ledger", "reserve", 2400, "transfer-001", "INR")
        assert second == first

        reversal = bank.reverse_transfer(first["transfer_ref"], "reversal-001")
        repeated_reversal = bank.reverse_transfer(first["transfer_ref"], "reversal-001")
        assert repeated_reversal == reversal
        assert bank.status(first["transfer_ref"])["status"] == "reversed"
        assert bank.status(first["transfer_ref"])["reversal_ref"] == reversal["reversal_ref"]

        entries = bank.statement()["entries"]
        assert [entry["entry_type"] for entry in entries] == [
            "transfer",
            "transfer_reversal",
        ]
        assert [entry["amount_minor"] for entry in entries] == [2400, -2400]
        assert bank.statement()["balances_minor"] == {"INR": 0}
        assert len(bank.operation_log()) == 4


def test_currency_is_required_and_never_defaulted() -> None:
    """tools.md section 6.1 (decision D00-54): every money field carries an ISO currency."""
    with MockBank() as bank:
        with pytest.raises(BankValidationError):
            bank.transfer("ledger", "reserve", 2400, "transfer-003", "")
        with pytest.raises(BankValidationError):
            bank.transfer("ledger", "reserve", 2400, "transfer-004", "inr")
        payment = bank.payout("vendor-account-7", 900, "INR", "pay-007")
        with pytest.raises(BankValidationError):
            bank.refund(payment["payment_ref"], 100, "refund-007", "USD")
        refund = bank.refund(payment["payment_ref"], 100, "refund-008", "INR")
        assert refund["currency"] == "INR"
