"""A large finance-shaped log for the performance acceptance test (plan section 4.3: closure over
a 15,000-event log under 200 ms). The log is a realistic incident: one poisoned document, a wide
tainted cascade that also drives predicate-read spread (rule R4, the main over-taint source), and
many independent clean lanes, so the closure does real work over most of the log.
"""

from __future__ import annotations

from .logbuilder import MUTABLE, LogBuilder

INVOICE_MUTABLE = MUTABLE["invoice"]


def build_big_log(target_events: int = 15_000, tainted_fraction: float = 0.5) -> LogBuilder:
    """A log of about `target_events` events whose damage set is a large fraction of it."""
    b = LogBuilder()
    b.doc_get("t_root", ["document:d_poison"])  # the root is read here
    b.write("t_root", "version:v_shared0", "vendor:V0", op="create")  # tainted shared vendor
    shared = "version:v_shared0"
    tainted_budget = int(target_events * tainted_fraction)
    i = 0
    previous = shared
    # Tainted cascade: each lane reads the shared tainted vendor or the previous lane's write,
    # writes an invoice version, runs a report query that R4 taints, and submits an effect.
    while len(b.events) < tainted_budget:
        task = f"t_tx{i}"
        b.read(task, [shared if i % 7 else previous], [f"invoice:INV{i}"])
        b.write(task, f"version:v_inv{i}", f"invoice:INV{i}", op="create")
        b.query(task, "invoice", ["status"], [f"version:v_inv{i}"], mutable=INVOICE_MUTABLE)
        if i % 3 == 0:
            b.effect(task, f"effect:e{i}")
        if i % 5 == 0:
            b.send(task, f"message:m{i}")
        previous = f"version:v_inv{i}"
        i += 1
    # Clean lanes: independent purchase orders the root never touched.
    j = 0
    while len(b.events) < target_events:
        task = f"t_clean{j}"
        b.write(task, f"version:v_clean{j}", f"purchase_order:PO{j}", op="create")
        b.read(task, [f"version:v_clean{j}"], [f"purchase_order:PO{j}"])
        b.query(task, "purchase_order", ["status"], [f"version:v_clean{j}"], mutable=["status"])
        j += 1
    return b
