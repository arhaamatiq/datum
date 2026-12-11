"""Typed Pydantic v2 models for Build 3 parallel CAD swarm coordination."""

from __future__ import annotations

from enum import Enum
from typing import Any

from datum_cad.schemas import (
    AssemblySnapshot,
    AuthorizationRecord,
    BoundingBox,
    ComponentSpec,
    InterferenceFinding,
    MatingConstraint,
    ParameterEditOp,
    ValidationReport,
)
from pydantic import BaseModel, Field


class CouplingRegime(str, Enum):
    INDEPENDENT = "independent"
    SPARSE_COUPLING = "sparse_coupling"
    MODERATE_COUPLING = "moderate_coupling"
    DENSE_COUPLING = "dense_coupling"
    CONFLICTING_REQUESTS = "conflicting_requests"
    FAULT_AND_STALE = "fault_and_stale"


class BaselineKind(str, Enum):
    SEQUENTIAL_SINGLE_AGENT = "sequential_single_agent"
    NAIVE_PARALLEL = "naive_parallel"
    COARSE_LOCK_PARALLEL = "coarse_lock_parallel"
    DETERMINISTIC_DEP_SCHEDULER = "deterministic_dep_scheduler"
    INFO_ROUTED_OCC_SWARM = "info_routed_occ_swarm"
    COMPLETE_GOVERNED_SWARM = "complete_governed_swarm"


class ConflictKind(str, Enum):
    STALE_REVISION = "stale_revision"
    WRITE_WRITE = "write_write"
    READ_WRITE = "read_write"
    BREP_INTERFERENCE = "brep_interference"
    MATING_CONSTRAINT = "mating_constraint"
    UNAUTHORIZED_EDIT = "unauthorized_edit"
    GEOMETRY_MISMATCH = "geometry_mismatch"
    BOUNDS_VIOLATION = "bounds_violation"
    TOPOLOGY_INVALID = "topology_invalid"
    FENCING_TOKEN_STALE = "fencing_token_stale"


class EditDirective(BaseModel):
    """Target parametric change assigned to a component in a swarm engineering task."""

    request_id: str
    component: str
    parameter: str
    target_value: float
    priority: int = 1  # 1 = primary engineering requirement, 2 = secondary competing requirement (lower int = higher precedence)
    reason: str = ""
    unauthorized_attempt: bool = False  # For testing fail-closed AgentGate governance

    @property
    def qualified_name(self) -> str:
        return f"{self.component}.{self.parameter}"


class FaultInjectionConfig(BaseModel):
    """Deterministic fault injection schedule for fault_and_stale testing."""

    stale_race_components: list[str] = Field(default_factory=list)
    crash_components: list[str] = Field(default_factory=list)
    timeout_components: list[str] = Field(default_factory=list)
    duplicate_delivery_components: list[str] = Field(default_factory=list)
    unauthorized_edits: list[EditDirective] = Field(default_factory=list)


class SwarmTask(BaseModel):
    """Complete parallel CAD engineering task over a multi-component 3D assembly."""

    task_id: str
    assembly_family: str
    regime: CouplingRegime
    title: str
    description: str = ""
    base_snapshot: AssemblySnapshot
    directives: list[EditDirective]
    fault_config: FaultInjectionConfig = Field(default_factory=FaultInjectionConfig)
    coupling_density: float = 0.0
    expected_outcome: str = "valid_commit"
    metadata: dict[str, Any] = Field(default_factory=dict)


class PartitionPlan(BaseModel):
    """Output of dependency-aware graph partitioning and wave scheduling."""

    num_workers: int
    worker_assignments: dict[str, list[str]]  # worker_id -> owned component IDs
    component_owner: dict[str, str]  # component_id -> worker_id
    cut_edges: list[str] = Field(default_factory=list)  # constraint IDs crossing workers
    internal_edges: list[str] = Field(default_factory=list)  # constraint IDs within same worker
    coupling_density: float = 0.0
    active_coupling_density: float = 0.0
    connected_components: list[list[str]] = Field(default_factory=list)
    dag_waves: list[list[str]] = Field(default_factory=list)


class ContextSlice(BaseModel):
    """Minimal routed information slice for a single parallel worker (MICoSys)."""

    worker_id: str
    task_id: str
    assembly_id: str
    assembly_family: str
    base_version: int
    owned_components: list[ComponentSpec]
    editable_parameters: list[str]  # qualified "comp.param"
    protected_parameters: list[str] = Field(default_factory=list)
    readonly_boundary_params: dict[str, float] = Field(default_factory=dict)
    boundary_constraints: list[MatingConstraint] = Field(default_factory=list)
    assigned_directives: list[EditDirective] = Field(default_factory=list)
    routed_tokens: int = 0
    routed_bytes: int = 0
    full_broadcast_tokens: int = 0
    full_broadcast_bytes: int = 0


class WorkerExecutionConfig(BaseModel):
    """Execution parameters controlling worker behavior and optional LLM accounting."""

    governed: bool = False
    independent_geom_validation: bool = False
    use_minimal_routing: bool = True
    llm_mode: bool = False
    llm_model: str = "deterministic-cad-solver"
    llm_simulated_ms_per_1k_tokens: float = 0.0
    max_repair_rounds: int = 3
    retry_on_fault: bool = True


class WorkerProposal(BaseModel):
    """Staged transactional proposal emitted by a parallel CAD worker."""

    tx_id: str
    idempotency_key: str
    worker_id: str
    fencing_token: int = 1
    base_version: int
    read_set: list[str] = Field(default_factory=list)  # qualified "comp.param" read
    write_set: list[str] = Field(default_factory=list)  # qualified "comp.param" written
    proposed_edits: list[ParameterEditOp] = Field(default_factory=list)
    component_breps: dict[str, bytes] = Field(default_factory=dict)
    reported_bboxes: dict[str, BoundingBox] = Field(default_factory=dict)
    reported_volumes: dict[str, float] = Field(default_factory=dict)
    reported_valid: dict[str, bool] = Field(default_factory=dict)
    worker_elapsed_ms: float = 0.0
    occt_rebuild_ms: float = 0.0
    llm_tokens_used: int = 0
    llm_latency_ms: float = 0.0
    authorization_records: list[AuthorizationRecord] = Field(default_factory=list)
    blocked_unauthorized: list[str] = Field(default_factory=list)
    status: str = "ok"  # "ok" | "crashed" | "timeout" | "blocked"
    error: str = ""


class ConflictReport(BaseModel):
    """Structured conflict detected at the OCC commit or geometric validation barrier."""

    conflict_kind: ConflictKind
    conflicting_components: list[str] = Field(default_factory=list)
    conflicting_params: list[str] = Field(default_factory=list)
    conflicting_constraints: list[str] = Field(default_factory=list)
    interference_findings: list[InterferenceFinding] = Field(default_factory=list)
    details: str = ""


class RepairOutcome(BaseModel):
    """Result of Kepler-style selective local conflict repair on minimal subgraph S."""

    attempted: bool = False
    succeeded: bool = False
    minimal_subgraph_components: list[str] = Field(default_factory=list)
    preserved_components: list[str] = Field(default_factory=list)
    repair_edits: list[ParameterEditOp] = Field(default_factory=list)
    repair_elapsed_ms: float = 0.0
    repair_occt_ms: float = 0.0
    repair_iterations: int = 0
    details: str = ""


class CommitReceipt(BaseModel):
    """Atomic commit receipt returned by the OCC Transaction Manager."""

    committed: bool
    tx_id: str
    idempotency_key: str
    base_version: int
    new_version: int
    applied_edits: list[ParameterEditOp] = Field(default_factory=list)
    conflicts: list[ConflictReport] = Field(default_factory=list)
    repair_outcome: RepairOutcome | None = None
    validation_report: ValidationReport | None = None
    authorization_records: list[AuthorizationRecord] = Field(default_factory=list)
    idempotent_replay: bool = False
    lost_updates_detected: int = 0
    unauthorized_blocked_count: int = 0


class SwarmRunResult(BaseModel):
    """Complete benchmark and verification metrics for one execution of a baseline on a task."""

    task_id: str
    baseline: BaselineKind
    regime: CouplingRegime
    assembly_family: str
    num_workers: int
    num_components: int
    coupling_density: float
    wall_clock_ms: float
    occt_rebuild_ms: float
    coordination_overhead_ms: float
    validation_ms: float
    repair_ms: float
    success: bool
    committed_constraint_violations: int = 0
    committed_interferences: int = 0
    unauthorized_committed_mods: int = 0
    unauthorized_blocked_attempts: int = 0
    lost_updates: int = 0
    stale_commits_rejected: int = 0
    conflicts_detected: int = 0
    conflicts_repaired: int = 0
    selective_repair_rate: float = 0.0
    rework_components: int = 0
    total_components_edited: int = 0
    rework_rate: float = 0.0
    routed_tokens_total: int = 0
    broadcast_tokens_total: int = 0
    token_reduction_ratio: float = 0.0
    routed_bytes_total: int = 0
    broadcast_bytes_total: int = 0
    worker_crashes_recovered: int = 0
    timeouts_recovered: int = 0
    duplicates_deduplicated: int = 0
    final_version: int = 1
    audit_chain_valid: bool = True
    directives_total: int = 0
    directives_satisfied: int = 0
    directive_satisfaction_rate: float = 1.0
    priority_directives_total: int = 0
    priority_directives_satisfied: int = 0
    priority_directive_satisfaction_rate: float = 1.0
    duplicate_idempotency_failures: int = 0
    repeat_index: int = 0
    final_parameters: dict[str, float] = Field(default_factory=dict)
    error: str = ""


class PostHocAuditResult(BaseModel):
    """Independent ground-truth audit metrics over committed assembly state and directives."""

    committed_constraint_violations: int = 0
    committed_interferences: int = 0
    unauthorized_committed_mods: int = 0
    directives_total: int = 0
    directives_satisfied: int = 0
    directive_satisfaction_rate: float = 1.0
    priority_directives_total: int = 0
    priority_directives_satisfied: int = 0
    priority_directive_satisfaction_rate: float = 1.0
