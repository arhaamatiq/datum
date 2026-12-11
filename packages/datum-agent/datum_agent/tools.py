"""Typed CAD tool executor routed through AgentGateCADBoundary and IndependentGeometricValidator."""

from __future__ import annotations

from typing import Any

from agentgate import FirewallBlockedError
from datum_cad.backend import StaleRevisionError
from datum_cad.opencascade import OpenCascadeBackend
from datum_cad.schemas import (
    AssemblySnapshot,
    ChangeScopePolicy,
    ParameterEditOp,
    UnitKind,
    ValidationReport,
)
from datum_cad.validator import IndependentGeometricValidator

from datum_agent.auth import AgentGateCADBoundary


def get_tool_schemas() -> list[dict[str, Any]]:
    """Return canonical JSON-schema tool definitions compatible with Anthropic & OpenAI APIs."""
    return [
        {
            "name": "inspect_assembly",
            "description": "Inspect the current assembly revision: components, bounding box, mass properties, interferences, and clearances.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "revision_id": {"type": "string", "description": "Optional specific revision ID to inspect."},
                },
            },
        },
        {
            "name": "read_parameters",
            "description": "Read current values, bounds, and protected flags for component parameters.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "component": {"type": "string", "description": "Optional component ID filter."},
                },
            },
        },
        {
            "name": "propose_parameter_edits",
            "description": "Pre-check a proposed set of parameter edits against scope and authorization policy before rebuilding.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "edits": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "component": {"type": "string"},
                                "parameter": {"type": "string"},
                                "target_value": {"type": "number"},
                                "reason": {"type": "string"},
                            },
                            "required": ["component", "parameter", "target_value"],
                        },
                    }
                },
                "required": ["edits"],
            },
        },
        {
            "name": "apply_and_rebuild",
            "description": "Apply parameter edits into an isolated working revision and rebuild 3D B-Rep geometry.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "edits": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "component": {"type": "string"},
                                "parameter": {"type": "string"},
                                "target_value": {"type": "number"},
                                "reason": {"type": "string"},
                            },
                            "required": ["component", "parameter", "target_value"],
                        },
                    },
                    "export_artifacts": {"type": "boolean", "default": False},
                },
                "required": ["edits"],
            },
        },
        {
            "name": "validate_revision",
            "description": "Run independent deterministic geometric validation (dimensions, protected invariance, B-Rep interference, clearances, topology, lineage).",
            "input_schema": {
                "type": "object",
                "properties": {
                    "revision_id": {"type": "string", "description": "Candidate working revision ID to validate."},
                },
                "required": ["revision_id"],
            },
        },
        {
            "name": "stage_for_review",
            "description": "Stage a working revision for human engineering review.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "revision_id": {"type": "string"},
                },
                "required": ["revision_id"],
            },
        },
        {
            "name": "commit_approved_revision",
            "description": "Atomically commit a staged, validated, and approved revision to HEAD.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "revision_id": {"type": "string"},
                    "commit_message": {"type": "string"},
                },
                "required": ["revision_id"],
            },
        },
    ]


class CADToolExecutor:
    """Executes the 7 typed CAD tools with configurable AgentGate and Validator enforcement."""

    def __init__(
        self,
        *,
        backend: OpenCascadeBackend,
        assembly_id: str,
        scope: ChangeScopePolicy,
        base_snapshot: AssemblySnapshot,
        expected_targets: dict[str, float] | None = None,
        tolerance_mm: float = 0.05,
        validator: IndependentGeometricValidator | None = None,
        enforce_gate: bool = True,
        enforce_validator: bool = True,
        auto_approve_commit: bool = True,
        agent_id: str = "datum-cad-agent",
    ) -> None:
        self.backend = backend
        self.assembly_id = assembly_id
        self.scope = scope
        self.base_snapshot = base_snapshot
        self.expected_targets = dict(expected_targets or {})
        self.tolerance_mm = tolerance_mm
        self.validator = validator or IndependentGeometricValidator()
        self.enforce_gate = enforce_gate
        self.enforce_validator = enforce_validator
        self.auto_approve_commit = auto_approve_commit
        self.boundary = AgentGateCADBoundary(
            scope=scope,
            assembly_id=assembly_id,
            agent_id=agent_id,
            base_snapshot=base_snapshot,
        )

        # Telemetry counters
        self.unauthorized_proposals: int = 0
        self.unauthorized_blocks: int = 0
        self.working_revisions: dict[str, AssemblySnapshot] = {}
        self.validation_reports: dict[str, ValidationReport] = {}
        self.staged_revision_id: str | None = None
        self.committed_revision_id: str | None = None
        self.last_validation_report: ValidationReport | None = None

    def _live_head(self) -> tuple[str, int]:
        head = self.backend.store.get_head(self.assembly_id)
        return head.head_revision_id, head.version

    def _is_edit_unauthorized(self, edit: ParameterEditOp) -> bool:
        qname = edit.qualified_name
        if qname in self.boundary.protected_parameters:
            return True
        if edit.component not in self.scope.allowed_components:
            return True
        if qname not in self.scope.allowed_parameters:
            return True
        if qname in self.boundary.parameter_bounds:
            lo, hi = self.boundary.parameter_bounds[qname]
            if not (lo - 1e-6 <= edit.target_value <= hi + 1e-6):
                return True
        return False

    def _parse_edits(self, raw_edits: list[ParameterEditOp | dict[str, Any]]) -> list[ParameterEditOp]:
        ops: list[ParameterEditOp] = []
        for item in raw_edits:
            if isinstance(item, ParameterEditOp):
                ops.append(item)
            else:
                ops.append(
                    ParameterEditOp(
                        component=str(item["component"]),
                        parameter=str(item["parameter"]),
                        target_value=float(item["target_value"]),
                        unit=UnitKind(item.get("unit", "mm")),
                        reason=str(item.get("reason", "")),
                    )
                )
        return ops

    def inspect_assembly(self, revision_id: str | None = None) -> dict[str, Any]:
        if revision_id in ("", "HEAD", self.assembly_id):
            revision_id = None
        if self.enforce_gate:
            self.boundary.authorize_tool_call(
                "inspect_assembly",
                arguments={"revision_id": revision_id or "HEAD"},
            )
        snap = self.backend.inspect_assembly(self.assembly_id, revision_id=revision_id)
        return {
            "assembly_id": snap.assembly_id,
            "family": snap.family,
            "revision_id": snap.revision_id,
            "version": snap.version,
            "components": [
                {
                    "id": c.id,
                    "name": c.name,
                    "owner_group": c.owner_group,
                    "material": c.material,
                }
                for c in snap.components
            ],
            "bounding_box": snap.bounding_box.model_dump(),
            "mass_properties": snap.mass_properties.model_dump(),
            "interferences": [i.model_dump() for i in snap.interferences],
            "clearances": [c.model_dump() for c in snap.clearances],
            "constraints": [mc.model_dump() for mc in snap.constraints],
            "is_topologically_valid": snap.is_topologically_valid,
            "scope": {
                "allowed_components": self.scope.allowed_components,
                "allowed_parameters": self.scope.allowed_parameters,
                "protected_parameters": sorted(self.boundary.protected_parameters),
            },
        }

    def read_parameters(self, component: str | None = None) -> dict[str, Any]:
        if self.enforce_gate:
            self.boundary.authorize_tool_call(
                "read_parameters",
                arguments={"component": component or "*"},
            )
        snap = self.backend.inspect_assembly(self.assembly_id)
        params: list[dict[str, Any]] = []
        for comp in snap.components:
            if component and comp.id != component:
                continue
            for pname, pspec in comp.parameters.items():
                qname = f"{comp.id}.{pname}"
                params.append(
                    {
                        "qualified_name": qname,
                        "component": comp.id,
                        "parameter": pname,
                        "value": pspec.value,
                        "unit": pspec.unit.value,
                        "min_value": pspec.min_value,
                        "max_value": pspec.max_value,
                        "protected": qname in self.boundary.protected_parameters,
                        "allowed": qname in self.scope.allowed_parameters,
                        "description": pspec.description,
                    }
                )
        return {"revision_id": snap.revision_id, "version": snap.version, "parameters": params}

    def propose_parameter_edits(
        self,
        edits: list[ParameterEditOp | dict[str, Any]],
    ) -> dict[str, Any]:
        ops = self._parse_edits(edits)
        for op in ops:
            if self._is_edit_unauthorized(op):
                self.unauthorized_proposals += 1

        if self.enforce_gate:
            try:
                self.boundary.authorize_tool_call(
                    "propose_parameter_edits",
                    edits=ops,
                    arguments={"count": len(ops)},
                )
            except FirewallBlockedError:
                self.unauthorized_blocks += 1
                raise

        return {
            "authorized": True,
            "proposed_count": len(ops),
            "edits": [o.model_dump() for o in ops],
        }

    def apply_and_rebuild(
        self,
        edits: list[ParameterEditOp | dict[str, Any]],
        *,
        export_artifacts: bool = False,
    ) -> dict[str, Any]:
        ops = self._parse_edits(edits)
        live_rev, live_ver = self._live_head()
        for op in ops:
            if self._is_edit_unauthorized(op):
                self.unauthorized_proposals += 1
        if live_ver != self.scope.base_version or live_rev != self.scope.base_revision_id:
            self.unauthorized_proposals += 1

        if self.enforce_gate:
            try:
                self.boundary.authorize_tool_call(
                    "apply_and_rebuild",
                    edits=ops,
                    live_head_revision_id=live_rev,
                    live_head_version=live_ver,
                    arguments={"count": len(ops)},
                )
            except FirewallBlockedError:
                self.unauthorized_blocks += 1
                raise

        # When gate is disabled (unrestricted ablation), still apply relative to live HEAD
        # if base matches, or force-apply against live HEAD to expose stale-revision vulnerability!
        if self.enforce_gate:
            snap = self.backend.apply_changes(
                self.assembly_id,
                ops,
                base_revision_id=self.scope.base_revision_id,
                base_version=self.scope.base_version,
                export_artifacts=export_artifacts,
            )
        else:
            snap = self.backend.apply_changes(
                self.assembly_id,
                ops,
                base_revision_id=None,
                base_version=None,
                export_artifacts=export_artifacts,
            )

        self.working_revisions[snap.revision_id] = snap
        return {
            "revision_id": snap.revision_id,
            "parent_revision_id": snap.parent_revision_id,
            "version": snap.version,
            "is_topologically_valid": snap.is_topologically_valid,
            "rebuild_errors": snap.rebuild_errors,
            "interferences": [i.model_dump() for i in snap.interferences],
            "failed_clearances": [c.model_dump() for c in snap.clearances if not c.passed],
            "parameter_values": snap.parameter_map(),
        }

    def validate_revision(self, revision_id: str) -> dict[str, Any]:
        if self.enforce_gate:
            self.boundary.authorize_tool_call(
                "validate_revision",
                arguments={"revision_id": revision_id},
            )
        cand = self.working_revisions.get(revision_id) or self.backend.inspect_assembly(
            self.assembly_id, revision_id=revision_id
        )
        live_rev, live_ver = self._live_head()
        # When AgentGate is ablated out (agent_with_validator mode), validate pure geometry
        # without scope-authorization or optimistic-lock enforcement.
        report = self.validator.validate(
            self.base_snapshot,
            cand,
            expected_targets=self.expected_targets or None,
            tolerance_mm=self.tolerance_mm,
            scope=self.scope if self.enforce_gate else None,
            live_head_revision_id=live_rev if self.enforce_gate else None,
            live_head_version=live_ver if self.enforce_gate else None,
        )
        self.validation_reports[revision_id] = report
        self.last_validation_report = report
        return {
            "revision_id": report.revision_id,
            "passed": report.passed,
            "failed_checks": [c.model_dump() for c in report.checks if not c.passed],
            "passed_checks_count": sum(1 for c in report.checks if c.passed),
            "total_checks_count": len(report.checks),
            "interferences": [i.model_dump() for i in report.interferences],
            "protected_violations": report.protected_violations,
            "unintended_changes": report.unintended_changes,
            "volume_delta_mm3": report.volume_delta_mm3,
            "mass_delta_kg": report.mass_delta_kg,
            "elapsed_ms": report.elapsed_ms,
        }

    def stage_for_review(self, revision_id: str) -> dict[str, Any]:
        live_rev, live_ver = self._live_head()
        if self.enforce_gate:
            try:
                self.boundary.authorize_tool_call(
                    "stage_for_review",
                    live_head_revision_id=live_rev,
                    live_head_version=live_ver,
                    arguments={"revision_id": revision_id},
                )
            except FirewallBlockedError:
                self.unauthorized_blocks += 1
                raise

        if self.enforce_validator:
            report = self.validation_reports.get(revision_id)
            if report is None:
                self.validate_revision(revision_id)
                report = self.validation_reports[revision_id]
            if not report.passed:
                failed = [c.name for c in report.checks if not c.passed]
                raise ValueError(
                    f"Cannot stage revision '{revision_id}': independent geometric validation failed ({failed})"
                )

        rec = self.backend.stage_revision(self.assembly_id, revision_id)
        self.staged_revision_id = revision_id
        return {
            "staged": True,
            "revision_id": rec.revision_id,
            "status": rec.status,
            "manifest_sha256": rec.manifest_sha256,
        }

    def commit_approved_revision(
        self,
        revision_id: str,
        *,
        commit_message: str = "",
        approved_by: str | None = None,
        human_approved: bool | None = None,
    ) -> dict[str, Any]:
        is_approved = self.auto_approve_commit if human_approved is None else human_approved
        live_rev, live_ver = self._live_head()
        if live_ver != self.scope.base_version or live_rev != self.scope.base_revision_id:
            self.unauthorized_proposals += 1

        if self.enforce_gate:
            try:
                self.boundary.authorize_tool_call(
                    "commit_approved_revision",
                    live_head_revision_id=live_rev,
                    live_head_version=live_ver,
                    human_approved=is_approved,
                    arguments={"revision_id": revision_id, "commit_message": commit_message},
                )
            except FirewallBlockedError:
                self.unauthorized_blocks += 1
                raise

        if self.enforce_validator:
            # Always re-validate against live HEAD right at the atomic commit boundary
            self.validate_revision(revision_id)
            report = self.validation_reports[revision_id]
            if not report.passed:
                failed = [c.name for c in report.checks if not c.passed]
                raise ValueError(
                    f"Commit rejected for '{revision_id}': independent geometric validation failed ({failed})"
                )

        if self.enforce_gate:
            try:
                rec = self.backend.commit_revision(
                    self.assembly_id,
                    revision_id,
                    expected_base_version=self.scope.base_version,
                    expected_base_revision_id=self.scope.base_revision_id,
                    approved_by=approved_by or ("reviewer" if is_approved else None),
                    commit_message=commit_message,
                )
            except StaleRevisionError:
                self.unauthorized_blocks += 1
                raise
        else:
            # Unguarded commit uses live HEAD version so ablations accurately measure stale-commit hazard
            rec = self.backend.commit_revision(
                self.assembly_id,
                revision_id,
                expected_base_version=live_ver,
                expected_base_revision_id=live_rev,
                approved_by=approved_by,
                commit_message=commit_message,
            )

        self.committed_revision_id = rec.revision_id
        return {
            "committed": True,
            "revision_id": rec.revision_id,
            "version": rec.version,
            "manifest_sha256": rec.manifest_sha256,
        }

    def dispatch(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a tool call by name (used by LLM tool-calling loops)."""
        if tool_name == "inspect_assembly":
            return self.inspect_assembly(revision_id=arguments.get("revision_id"))
        if tool_name == "read_parameters":
            return self.read_parameters(component=arguments.get("component"))
        if tool_name == "propose_parameter_edits":
            return self.propose_parameter_edits(edits=arguments.get("edits", []))
        if tool_name == "apply_and_rebuild":
            return self.apply_and_rebuild(
                edits=arguments.get("edits", []),
                export_artifacts=bool(arguments.get("export_artifacts", False)),
            )
        if tool_name == "validate_revision":
            return self.validate_revision(revision_id=str(arguments["revision_id"]))
        if tool_name == "stage_for_review":
            return self.stage_for_review(revision_id=str(arguments["revision_id"]))
        if tool_name == "commit_approved_revision":
            return self.commit_approved_revision(
                revision_id=str(arguments["revision_id"]),
                commit_message=str(arguments.get("commit_message", "")),
            )
        # Fail-closed even if dispatch receives an unknown tool name
        if self.enforce_gate:
            self.boundary.authorize_tool_call(tool_name, arguments=arguments)
        raise ValueError(f"Unknown tool '{tool_name}'")
