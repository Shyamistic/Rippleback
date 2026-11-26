# rb-verify

The independent verifier. Separate package, separate virtual environment, separate author.

```bash
cd verify
python3.13 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/rb-verify bundle.zip --pubkey KEY --bank-statement statement.json
```

What to read, and nothing else:

- `../contracts/bundle.md` — the bundle layout, the eight checks, the CLI, the report, the ten
  mutation tests.
- `../contracts/receipt.schema.json` — the receipt, including the signature and Merkle rules.
- `../contracts/closure_spec.md` — rules R1 to R4 and the `queue.claim` refinement, to reimplement
  the closure for check 3, plus the test vectors in `../contracts/fixtures/closure/`.
- `../contracts/events.schema.json` — the event shape and the chain rule, for check 1.

Do not read `../rippleback/`. If a contract does not say enough to implement a check, that is a
contract bug: report it to the owner instead of looking at the implementation. The whole value of
this package is that it was written blind.
