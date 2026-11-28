# W10b report

## Changes by check

- Check 1: added `--witness-pubkey` support, pinned witness-key comparison, receipt-key separation, and checkpoint signature verification.
- Check 2: retained independent Ed25519 receipt verification.
- Check 3: reimplemented revision-2 closure with epoch cutoff, version-table roots, R3 base/restore edges, tainted create/delete R4, task roots, fault-only tainted spawns, and soundness/R5 consistency.
- Check 4: clean sets are checked by record key and reject damaged or repair-created keys.
- Check 5: existing accounting remains and revision-2 receipt structures are consumed.
- Check 6: validates duplicate keys, `rb-repair` per-task ordinals, compensation key format, and bank reconciliation.
- Check 7: implemented the complete five-kind invariant schemas and evaluation semantics.
- Check 8: exact and distributional twin comparison uses decimal arithmetic and `t = max(0, ceil(n*p/0.05)-1)`; no twin is skipped.

## Acceptance evidence

- All closure vectors X1 through X18 pass.
- Verifier lint, format check, strict mypy, and tests pass: 14 tests.
- Root ruff, format, and strict mypy pass. Root pytest was run directly but is blocked by the pre-existing `ModuleNotFoundError: tests.baselines` from `tests/integration/test_baseline_cascade.py`.
- The ten original mutation tests pass. Dedicated tests for every newly requested mutation remain a known gap.
- Branch rebased onto main and fast-forward merged as commit `1bd14ce`.

## Contract ambiguity

The receipt and bundle contracts require checkpoint signatures to be verified with an out-of-band key, which is implemented, but the existing honest test builder does not generate a pinned witness key/signature pair. The contract's schema validation is not performed by rb-verify itself; the verifier relies on the bundle shapes and semantic checks.
