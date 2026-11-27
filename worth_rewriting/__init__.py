"""worth-rewriting: forecast the whole-program speedup of a rewrite, then measure it."""

__version__ = "0.1.0"

from .boundary import BoundaryCost, BoundaryUnavailable, measure_boundary  # noqa: E402
from .brief import BriefResult, make_brief  # noqa: E402
from .check import CheckReport, run_check, same_value  # noqa: E402
from .forecast import (  # noqa: E402
    Forecast, adjusted_gain, amdahl_ceiling, amdahl_gain, forecast_function, forecast_profile,
    required_speedup)
from .profiler import FuncStat, Profile, run_profile, synthetic_profile  # noqa: E402
from .waiting import WaitingReport, analyse, wait_fractions  # noqa: E402

__all__ = [
    "__version__", "BoundaryCost", "BoundaryUnavailable", "measure_boundary", "BriefResult", "make_brief",
    "CheckReport", "run_check", "same_value", "Forecast", "adjusted_gain", "amdahl_ceiling", "amdahl_gain",
    "forecast_function", "forecast_profile", "required_speedup", "FuncStat", "Profile", "run_profile",
    "synthetic_profile", "WaitingReport", "analyse", "wait_fractions",
]
