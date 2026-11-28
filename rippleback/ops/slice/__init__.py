"""The four-agent demo slice behind the ops endpoint (W29 milestone A).

The W05 scripted agents run the G1 finance workload through the W05 fake gateway, hosted inside
the ops process on loopback. A recording subclass of the fake writes contract-shaped sealed events
and the action log the ops tools read. It stands in for the real gateway until W03, W06, W07 and
W08 are on main; `rippleback.ops.gateway_backend` is the adapter that replaces it.
"""

from .backend import SliceBackend

__all__ = ["SliceBackend"]
