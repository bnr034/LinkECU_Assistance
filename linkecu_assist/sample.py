"""One decoded runtime snapshot from the ECU CAN stream."""
from __future__ import annotations

from dataclasses import dataclass


# Link CAN Lambda status 6 = "Operating" (linkecu.com/documentation/canlambda.pdf).
CAN_LAMBDA_OPERATING = 6


@dataclass
class Sample:
    t: float                      # seconds, monotonic
    rpm: float
    load: float                   # fuel table Y-axis value (e.g. MAP kPa)
    lambda1: float                # measured
    lambda_target: float
    ect_c: float
    iat_c: float = 25.0
    tps: float = 0.0
    cll_trim_pct: float = 0.0     # closed loop lambda trim, +% = adding fuel
    accel_enrich: float = 0.0     # ECU accel fuel (any non-zero = transient)
    inj_pw_ms: float = 3.0
    lambda_status: int = CAN_LAMBDA_OPERATING
    knock_count: int = 0          # cumulative knock events (increments = knock)
