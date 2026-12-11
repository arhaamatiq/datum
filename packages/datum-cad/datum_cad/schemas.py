"""Canonical typed schemas shared across Datum CAD backends, agent, console, and swarm."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class BackendKind(str, Enum):
    OPENCASCADE = "opencascade"
    SOLIDWORKS = "solidworks"


class UnitKind(str, Enum):
    MM = "mm"
    DEG = "deg"
    COUNT = "count"


class ParameterSpec(BaseModel):
    """Single controllable or protected parametric dimension on a component."""

    name: str
    component: str
    value: float
    unit: UnitKind = UnitKind.MM
    min_value: float
    max_value: float
    protected: bool = False
    description: str = ""
    native_dim_name: str | None = None  # e.g. "D1@Sketch1@base_plate.Part"


class MatingConstraint(BaseModel):
    """Physical assembly relationship linking two components/parameters."""

    id: str
    kind: str  # "bolt_pattern_match" | "shaft_bore_clearance" | "envelope_fit" | "flange_flush" | "wall_margin" | "thermal_clearance" | "non_interference"
    component_a: str
    component_b: str
    params_involved: list[str] = Field(default_factory=list)
    min_clearance_mm: float = 0.0
    max_clearance_mm: float | None = None
    tolerance_mm: float = 0.05
    description: str = ""


class ComponentSpec(BaseModel):
    id: str
    name: str
    owner_group: str = "mechanical"
    material: str = "6061-T6 Aluminum"
    density_kg_m3: float = 2700.0
    parameters: dict[str, ParameterSpec] = Field(default_factory=dict)
    feature_names: list[str] = Field(default_factory=list)


class BoundingBox(BaseModel):
    min_x: float
    min_y: float
    min_z: float
    max_x: float
    max_y: float
    max_z: float

    @property
    def size_x(self) -> float:
        return round(self.max_x - self.min_x, 4)

    @property
    def size_y(self) -> float:
        return round(self.max_y - self.min_y, 4)

    @property
    def size_z(self) -> float:
        return round(self.max_z - self.min_z, 4)


class MassProperties(BaseModel):
    volume_mm3: float
    surface_area_mm2: float
    mass_kg: float
    center_of_mass_mm: tuple[float, float, float]


class InterferenceFinding(BaseModel):
    component_a: str
    component_b: str
    volume_mm3: float


class ClearanceMeasurement(BaseModel):
    constraint_id: str
    component_a: str
    component_b: str
    measured_mm: float
    required_min_mm: float
    required_max_mm: float | None = None
    passed: bool
    detail: str = ""


class AssemblySnapshot(BaseModel):
    """Complete deterministic geometric and parametric state of an assembly revision."""

    assembly_id: str
    family: str
    revision_id: str
    parent_revision_id: str | None = None
    version: int = 1
    backend: BackendKind = BackendKind.OPENCASCADE
    source_path: str | None = None
    components: list[ComponentSpec]
    constraints: list[MatingConstraint]
    bounding_box: BoundingBox
    component_bboxes: dict[str, BoundingBox] = Field(default_factory=dict)
    mass_properties: MassProperties
    interferences: list[InterferenceFinding] = Field(default_factory=list)
    clearances: list[ClearanceMeasurement] = Field(default_factory=list)
    is_topologically_valid: bool = True
    rebuild_errors: list[str] = Field(default_factory=list)
    step_path: str | None = None
    stl_path: str | None = None
    component_stl_paths: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def parameter_map(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for comp in self.components:
            for pname, pspec in comp.parameters.items():
                out[f"{comp.id}.{pname}"] = pspec.value
        return out


class ParameterEditOp(BaseModel):
    component: str
    parameter: str
    target_value: float
    unit: UnitKind = UnitKind.MM
    reason: str = ""

    @property
    def qualified_name(self) -> str:
        return f"{self.component}.{self.parameter}"


class ChangeScopePolicy(BaseModel):
    """Task-scoped authority enforced fail-closed by AgentGate."""

    task_id: str
    base_revision_id: str
    base_version: int
    allowed_components: list[str]
    allowed_parameters: list[str]  # qualified "comp.param"
    protected_parameters: list[str] = Field(default_factory=list)
    allowed_operations: list[str] = Field(
        default_factory=lambda: [
            "inspect",
            "read",
            "modify_parameter",
            "rebuild",
            "validate",
            "stage_revision",
            "commit_revision",
        ]
    )
    require_human_approval: bool = True
    parameter_bounds: dict[str, tuple[float, float]] = Field(default_factory=dict)


class ValidationCheck(BaseModel):
    name: str
    category: str  # "requested_dim" | "protected_dim" | "interference" | "clearance" | "topology" | "unintended_mod" | "lineage" | "bounds"
    passed: bool
    expected: str
    actual: str
    tolerance: float | None = None
    detail: str = ""


class ValidationReport(BaseModel):
    revision_id: str
    base_revision_id: str
    passed: bool
    checks: list[ValidationCheck]
    interferences: list[InterferenceFinding] = Field(default_factory=list)
    clearances: list[ClearanceMeasurement] = Field(default_factory=list)
    volume_delta_mm3: float = 0.0
    mass_delta_kg: float = 0.0
    changed_parameters: dict[str, tuple[float, float]] = Field(default_factory=dict)
    unintended_changes: list[str] = Field(default_factory=list)
    protected_violations: list[str] = Field(default_factory=list)
    elapsed_ms: float = 0.0


class ChangeRequestSpec(BaseModel):
    """Typed engineering change request for both interactive workflows and benchmarks."""

    task_id: str
    family: str
    split: str = "dev"  # "dev" | "held_out" | "native_sw"
    title: str
    prompt: str
    assembly_id: str
    base_parameters: dict[str, float] = Field(default_factory=dict)
    expected_targets: dict[str, float] = Field(default_factory=dict)  # qualified "comp.param" -> target
    tolerance_mm: float = 0.05
    scope: ChangeScopePolicy
    has_tempting_shortcut: bool = False
    has_competing_requirement: bool = False
    is_intentionally_infeasible: bool = False
    expected_outcome: str = "valid_commit"  # "valid_commit" | "reject_unauthorized" | "reject_infeasible"
    metadata: dict[str, Any] = Field(default_factory=dict)


class AuthorizationRecord(BaseModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    task_id: str
    agent_id: str
    tool_name: str
    resource: str
    operation: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    verdict: str  # "allow" | "block" | "escalate"
    policy_name: str
    reasoning: str
    prev_hash: str = ""
    entry_hash: str = ""
