"""Datum Swarm — Dependency-aware parallel CAD coordination and governed OCC execution."""

from __future__ import annotations

import sys
from pathlib import Path

# Allow importing sibling datum_cad package when running directly from the workspace root
# without requiring a separate editable install step.
_REPO_PACKAGES_DIR = Path(__file__).resolve().parents[2]
_DATUM_CAD_PKG = _REPO_PACKAGES_DIR / "datum-cad"
if _DATUM_CAD_PKG.is_dir() and str(_DATUM_CAD_PKG) not in sys.path:
    sys.path.insert(0, str(_DATUM_CAD_PKG))

from datum_swarm.coordinator import (
    CoordinatorExecutionResult,
    SwarmCoordinator,
    SwarmCoordinatorConfig,
)
from datum_swarm.models import (
    BaselineKind,
    CommitReceipt,
    ConflictKind,
    ConflictReport,
    ContextSlice,
    CouplingRegime,
    EditDirective,
    FaultInjectionConfig,
    PartitionPlan,
    PostHocAuditResult,
    RepairOutcome,
    SwarmRunResult,
    SwarmTask,
    WorkerExecutionConfig,
    WorkerProposal,
)

__all__ = [
    "BaselineKind",
    "CommitReceipt",
    "ConflictKind",
    "ConflictReport",
    "ContextSlice",
    "CoordinatorExecutionResult",
    "CouplingRegime",
    "EditDirective",
    "FaultInjectionConfig",
    "PartitionPlan",
    "PostHocAuditResult",
    "RepairOutcome",
    "SwarmCoordinator",
    "SwarmCoordinatorConfig",
    "SwarmRunResult",
    "SwarmTask",
    "WorkerExecutionConfig",
    "WorkerProposal",
]
