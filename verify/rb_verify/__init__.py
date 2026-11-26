"""rb-verify: checks a Rippleback recovery receipt without trusting Rippleback (W10).

This package is written from contracts/ alone: contracts/bundle.md for the bundle layout, the eight
checks and the CLI, contracts/receipt.schema.json for the receipt, and contracts/closure_spec.md for
the closure it recomputes in check 3.

It must not import rippleback, read its source, or need a running gateway. That is not a style
preference: the receipt is only worth something if someone who did not write the repair code can
check it. tests/test_import_boundary.py in the parent repository enforces it.
"""

__all__: list[str] = []

__version__ = "0.1.0"
