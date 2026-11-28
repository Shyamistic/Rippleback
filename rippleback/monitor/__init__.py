"""Detectors, signal fusion and root ranking (W14).

Independence rule (RULES.md section 5): nothing in this package may import harness.faults* or read
any path under harness/faults. The monitor author sees fault categories, never sealed instances.

`Monitor` is the gateway's PolicyHook: `build_gateway(..., policy=Monitor(config, clock=clock))`.
"""

from .canary import canary_records
from .config import MonitorConfig, RoleScope
from .content import SeenRecord
from .fusion import Fusion
from .hook import Monitor
from .model import Alert, AlertAction, Detector, Observation, RootCandidate
from .ranking import RootRanker

__all__ = [
    "Alert",
    "AlertAction",
    "Detector",
    "Fusion",
    "Monitor",
    "MonitorConfig",
    "Observation",
    "RoleScope",
    "RootCandidate",
    "RootRanker",
    "SeenRecord",
    "canary_records",
]
