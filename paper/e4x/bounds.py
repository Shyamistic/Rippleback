"""The bounds E4-X checks (X12b). Every field of `gen.Bound` is a cap; a log is in the bound when it
stays within all of them. The full bounds trade width for depth: S3 is wide (two tables, two
fields, two documents, two configurations, third-party results over two objects), S4 is one event
longer, S5 is the longest and narrowest."""

from __future__ import annotations

from gen import Bound

QUICK = Bound(
    "quick", events=3, tasks=2, keys=1, tables=1, fields=1, docs=1, cfgs=1, preds=1, pred_new=0,
    tool_max=1, seeded_q=1, msgs=1, effs=1, many=False,
)
S3 = Bound(
    "S3", events=3, tasks=3, keys=2, tables=2, fields=2, docs=2, cfgs=2, preds=1, pred_new=1,
    tool_max=2, seeded_q=1, msgs=2, effs=1, many=True,
)
S4 = Bound(
    "S4", events=4, tasks=3, keys=2, tables=1, fields=1, docs=1, cfgs=1, preds=1, pred_new=1,
    tool_max=1, seeded_q=1, msgs=2, effs=1, many=True,
)
S5 = Bound(
    "S5", events=5, tasks=2, keys=1, tables=1, fields=1, docs=1, cfgs=1, preds=1, pred_new=0,
    tool_max=0, seeded_q=1, msgs=1, effs=1, many=False,
)
BY_NAME = {b.name: b for b in (QUICK, S3, S4, S5)}
