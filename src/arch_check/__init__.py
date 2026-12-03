"""arch-check: keep architecture docs and tier boundaries honest in a live repository."""

from __future__ import annotations

from ._common import ConfigError, Finding
from .boundaries import (
    BoundaryConfig,
    Unit,
    check_boundaries,
    load_boundary_config,
    unit_for_path,
)
from .claims import (
    Claim,
    ClaimBaseline,
    check_claims,
    iter_claims,
    load_claim_baseline,
)
from .diagram import (
    check_diagram,
    collect_live_metrics,
    projection_fingerprint,
    render_html,
    write_diagram,
)
from .silent_except import (
    SilentExceptBaseline,
    check_silent_except,
    load_baseline,
    scan_repo,
    silent_handler_lines,
    write_baseline,
)

__version__ = "0.1.0"

__all__ = [
    "BoundaryConfig",
    "Claim",
    "ClaimBaseline",
    "ConfigError",
    "Finding",
    "SilentExceptBaseline",
    "Unit",
    "__version__",
    "check_boundaries",
    "check_claims",
    "check_diagram",
    "check_silent_except",
    "collect_live_metrics",
    "iter_claims",
    "load_baseline",
    "load_boundary_config",
    "load_claim_baseline",
    "projection_fingerprint",
    "render_html",
    "scan_repo",
    "silent_handler_lines",
    "unit_for_path",
    "write_baseline",
    "write_diagram",
]
