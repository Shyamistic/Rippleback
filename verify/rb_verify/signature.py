"""Ed25519 receipt signature verification."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .bundle import Bundle, BundleError
from .canonical import decode_base64, jcs
from .models import CheckResult, JsonObject


def check_signature(bundle: Bundle, receipt: JsonObject, cli_pubkey: str) -> CheckResult:
    try:
        bundle_key = decode_base64(bundle.require("pubkey.ed25519.b64").decode("ascii").strip())
    except (BundleError, UnicodeError, TypeError, ValueError) as exc:
        return CheckResult(
            2, "signature", "fail", f"bundle public key is invalid: {exc}", "E_PUBKEY_MISMATCH"
        )
    try:
        supplied_key = _read_key_argument(cli_pubkey)
    except (OSError, UnicodeError, TypeError, ValueError) as exc:
        return CheckResult(
            2,
            "signature",
            "fail",
            f"command-line public key is invalid: {exc}",
            "E_PUBKEY_MISMATCH",
        )
    if len(bundle_key) != 32 or supplied_key != bundle_key:
        return CheckResult(
            2, "signature", "fail", "command-line key differs from bundle key", "E_PUBKEY_MISMATCH"
        )

    signature = receipt.get("signature")
    if not isinstance(signature, dict):
        return CheckResult(
            2, "signature", "fail", "receipt signature is missing", "E_SIGNATURE_INVALID"
        )
    try:
        receipt_key = decode_base64(_string(signature.get("public_key")))
        signature_value = decode_base64(_string(signature.get("value")))
    except (TypeError, ValueError) as exc:
        return CheckResult(
            2, "signature", "fail", f"receipt signature is invalid: {exc}", "E_SIGNATURE_INVALID"
        )
    if receipt_key != bundle_key:
        return CheckResult(
            2, "signature", "fail", "receipt key differs from bundle key", "E_PUBKEY_MISMATCH"
        )
    if len(signature_value) != 64:
        return CheckResult(
            2, "signature", "fail", "receipt signature is not 64 bytes", "E_SIGNATURE_INVALID"
        )
    unsigned = dict(receipt)
    unsigned.pop("signature", None)
    try:
        Ed25519PublicKey.from_public_bytes(bundle_key).verify(signature_value, jcs(unsigned))
    except (ValueError, InvalidSignature) as exc:
        return CheckResult(
            2, "signature", "fail", f"Ed25519 verification failed: {exc}", "E_SIGNATURE_INVALID"
        )
    return CheckResult(2, "signature", "pass", "receipt signature verifies under the supplied key")


def _read_key_argument(argument: str) -> bytes:
    path = Path(argument)
    if path.is_file():
        value = path.read_text(encoding="ascii").strip()
    else:
        value = argument.strip()
    return decode_base64(value)


def _string(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("expected base64 string")
    return value
