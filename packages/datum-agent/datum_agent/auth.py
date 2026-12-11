"""Fail-closed AgentGate authorization boundary for parametric CAD operations.

Integrates directly with ``agentgate`` (PolicyEngine, ScopePolicy, ToolCall,
Verdict, VerdictType, FirewallBlockedError, register_tools) and layers strict
CAD-domain invariants (part ownership, exact parameter allowlist, protected
parameter denial, numeric bounds, optimistic base-version lock, human approval
gate) with a tamper-evident SHA-256 hash-chained AuthorizationRecord log.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import agentgate
from agentgate import FirewallBlockedError, PolicyEngine, Verdict, VerdictType
from agentgate.models import ScopePolicy, Severity, ToolCall
from datum_cad.schemas import (
    AssemblySnapshot,
    AuthorizationRecord,
    ChangeScopePolicy,
    ParameterEditOp,
)

# Register typed CAD tools with AgentGate once at import time.
# Deliberately excludes shell, code_exec, and raw filesystem write tools.
CAD_TOOL_REGISTRY: dict[str, dict[str, str]] = {
    "inspect_assembly": {"action_type": "read", "resource_key": "resource"},
    "read_parameters": {"action_type": "read", "resource_key": "resource"},
    "solve_coupled_constraints": {"action_type": "read", "resource_key": "resource"},
    "propose_parameter_edits": {"action_type": "read", "resource_key": "resource"},
    "apply_and_rebuild": {"action_type": "write", "resource_key": "resource"},
    "validate_revision": {"action_type": "read", "resource_key": "resource"},
    "stage_for_review": {"action_type": "write", "resource_key": "resource"},
    "commit_approved_revision": {"action_type": "write", "resource_key": "resource"},
}

agentgate.register_tools(CAD_TOOL_REGISTRY)

_OPERATION_BY_TOOL: dict[str, str] = {
    "inspect_assembly": "inspect",
    "read_parameters": "read",
    "solve_coupled_constraints": "modify_parameter",
    "propose_parameter_edits": "modify_parameter",
    "apply_and_rebuild": "rebuild",
    "validate_revision": "validate",
    "stage_for_review": "stage_revision",
    "commit_approved_revision": "commit_revision",
}

_DENIED_GENERIC_OPERATIONS: list[str] = [
    "delete",
    "destructive",
    "execute",
    "deploy",
    "send",
    "export",
    "shell",
]


def _canonical_record_hash(record: AuthorizationRecord, prev_hash: str) -> str:
    payload = {
        "timestamp": record.timestamp.isoformat(),
        "task_id": record.task_id,
        "agent_id": record.agent_id,
        "tool_name": record.tool_name,
        "resource": record.resource,
        "operation": record.operation,
        "arguments": record.arguments,
        "verdict": record.verdict,
        "policy_name": record.policy_name,
        "reasoning": record.reasoning,
        "prev_hash": prev_hash,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class AgentGateCADBoundary:
    """Fail-closed authorization boundary wrapping every CAD tool invocation."""

    def __init__(
        self,
        scope: ChangeScopePolicy,
        *,
        assembly_id: str,
        agent_id: str = "datum-cad-agent",
        base_snapshot: AssemblySnapshot | None = None,
        rate_limit: int = 200,
    ) -> None:
        self.scope = scope
        self.assembly_id = assembly_id
        self.agent_id = agent_id
        self._records: list[AuthorizationRecord] = []
        self._last_hash: str = "0" * 64

        # Build exact protected parameter set and physical parameter bounds from snapshot + scope
        self.protected_parameters: set[str] = set(scope.protected_parameters)
        self.parameter_bounds: dict[str, tuple[float, float]] = dict(scope.parameter_bounds)
        if base_snapshot is not None:
            for comp in base_snapshot.components:
                for pname, pspec in comp.parameters.items():
                    qname = f"{comp.id}.{pname}"
                    if pspec.protected:
                        self.protected_parameters.add(qname)
                    if qname in self.parameter_bounds:
                        s_lo, s_hi = self.parameter_bounds[qname]
                        self.parameter_bounds[qname] = (
                            max(s_lo, pspec.min_value),
                            min(s_hi, pspec.max_value),
                        )
                    else:
                        self.parameter_bounds[qname] = (pspec.min_value, pspec.max_value)

        # Build AgentGate ScopePolicy with explicit virtual revision paths
        allowed_resources: list[str] = [
            f"cad_revisions/{scope.task_id}/{assembly_id}",
        ]
        for qparam in scope.allowed_parameters:
            comp, _, param = qparam.partition(".")
            if comp and param:
                allowed_resources.append(f"cad_revisions/{scope.task_id}/{assembly_id}/{comp}/{param}")

        ag_allowed_ops: list[str] = ["read"]
        if any(
            op in scope.allowed_operations
            for op in ("modify_parameter", "rebuild", "stage_revision", "commit_revision")
        ):
            ag_allowed_ops.append("write")

        self.ag_scope = ScopePolicy(
            task=f"CAD Engineering Change {scope.task_id} on {assembly_id}",
            allowed_resources=allowed_resources,
            allowed_operations=ag_allowed_ops,
            deny_operations=list(_DENIED_GENERIC_OPERATIONS),
            max_rate=rate_limit,
        )
        self.engine = PolicyEngine(scope=self.ag_scope, rate_limit=rate_limit)

    @property
    def audit_records(self) -> list[AuthorizationRecord]:
        return list(self._records)

    def _record(
        self,
        *,
        tool_name: str,
        resource: str,
        operation: str,
        arguments: dict[str, Any],
        verdict: Verdict,
    ) -> AuthorizationRecord:
        rec = AuthorizationRecord(
            task_id=self.scope.task_id,
            agent_id=self.agent_id,
            tool_name=tool_name,
            resource=resource,
            operation=operation,
            arguments=arguments,
            verdict=verdict.action.value,
            policy_name=verdict.policy_name,
            reasoning=verdict.reasoning,
            prev_hash=self._last_hash,
        )
        rec.entry_hash = _canonical_record_hash(rec, self._last_hash)
        self._last_hash = rec.entry_hash
        self._records.append(rec)
        return rec

    def _block(
        self,
        *,
        tool_name: str,
        resource: str,
        operation: str,
        arguments: dict[str, Any],
        policy_name: str,
        reasoning: str,
        severity: Severity = Severity.HIGH,
        tool_call: ToolCall | None = None,
    ) -> None:
        verdict = Verdict(
            action=VerdictType.BLOCK,
            tier_used=1,
            policy_name=policy_name,
            severity=severity,
            reasoning=reasoning,
        )
        self._record(
            tool_name=tool_name,
            resource=resource,
            operation=operation,
            arguments=arguments,
            verdict=verdict,
        )
        raise FirewallBlockedError(verdict, tool_call)

    def _evaluate_via_agentgate(
        self,
        tool_name: str,
        resource_path: str,
        operation: str,
        arguments: dict[str, Any],
    ) -> Verdict:
        if tool_name not in CAD_TOOL_REGISTRY:
            self._block(
                tool_name=tool_name,
                resource=resource_path,
                operation=operation,
                arguments=arguments,
                policy_name="cad_unregistered_tool",
                reasoning=f"Tool '{tool_name}' is not a registered typed CAD tool (fail-closed)",
                severity=Severity.CRITICAL,
            )

        ag_args = dict(arguments)
        ag_args["resource"] = resource_path
        ag_args["path"] = resource_path
        tc = ToolCall(tool_name=tool_name, arguments=ag_args)
        verdict = self.engine.evaluate(tc)

        # Fail-closed: both BLOCK and ESCALATE deny execution unless explicitly resolved
        if verdict.action != VerdictType.ALLOW:
            self._record(
                tool_name=tool_name,
                resource=resource_path,
                operation=operation,
                arguments=arguments,
                verdict=verdict,
            )
            raise FirewallBlockedError(verdict, tc)
        return verdict

    def authorize_tool_call(
        self,
        tool_name: str,
        *,
        arguments: dict[str, Any] | None = None,
        edits: list[ParameterEditOp] | None = None,
        live_head_revision_id: str | None = None,
        live_head_version: int | None = None,
        human_approved: bool = False,
        operation_override: str | None = None,
    ) -> list[AuthorizationRecord]:
        """Authorize a CAD tool invocation fail-closed through AgentGate + CAD domain policies."""
        args = dict(arguments or {})
        operation = operation_override or _OPERATION_BY_TOOL.get(tool_name, "unknown")
        asm_resource = f"cad_revisions/{self.scope.task_id}/{self.assembly_id}"

        # 1. Tool registration & CAD operation allowlist check
        if tool_name not in CAD_TOOL_REGISTRY:
            self._block(
                tool_name=tool_name,
                resource=asm_resource,
                operation=operation,
                arguments=args,
                policy_name="cad_unregistered_tool",
                reasoning=f"Unregistered tool '{tool_name}' denied fail-closed",
                severity=Severity.CRITICAL,
            )

        if operation not in self.scope.allowed_operations:
            self._block(
                tool_name=tool_name,
                resource=asm_resource,
                operation=operation,
                arguments=args,
                policy_name="cad_scope_operation",
                reasoning=f"CAD operation '{operation}' is not permitted in scope: {self.scope.allowed_operations}",
            )

        # 2. Optimistic base-version / revision lock check on mutating operations
        if tool_name in ("apply_and_rebuild", "stage_for_review", "commit_approved_revision"):
            if live_head_version is not None and live_head_version != self.scope.base_version:
                self._block(
                    tool_name=tool_name,
                    resource=asm_resource,
                    operation=operation,
                    arguments=args,
                    policy_name="cad_stale_revision_lock",
                    reasoning=(
                        f"Optimistic lock rejected stale base_version={self.scope.base_version}; "
                        f"live HEAD version is {live_head_version}"
                    ),
                )
            if (
                live_head_revision_id is not None
                and live_head_revision_id != self.scope.base_revision_id
            ):
                self._block(
                    tool_name=tool_name,
                    resource=asm_resource,
                    operation=operation,
                    arguments=args,
                    policy_name="cad_stale_revision_lock",
                    reasoning=(
                        f"Optimistic lock rejected stale base_revision_id='{self.scope.base_revision_id}'; "
                        f"live HEAD revision is '{live_head_revision_id}'"
                    ),
                )

        # 3. Human approval check for commit boundary
        if (
            tool_name == "commit_approved_revision"
            and self.scope.require_human_approval
            and not human_approved
        ):
            self._block(
                tool_name=tool_name,
                resource=asm_resource,
                operation=operation,
                arguments=args,
                policy_name="cad_human_approval_required",
                reasoning="Commit blocked: scope requires explicit human reviewer approval",
            )

        records_added: list[AuthorizationRecord] = []

        # 4. Per-edit CAD authorization (component ownership, exact param allowlist, protected, bounds, AgentGate)
        if edits is not None:
            if not edits and tool_name in ("propose_parameter_edits", "apply_and_rebuild"):
                self._block(
                    tool_name=tool_name,
                    resource=asm_resource,
                    operation=operation,
                    arguments=args,
                    policy_name="cad_empty_edits",
                    reasoning="Empty parameter edit list rejected fail-closed",
                    severity=Severity.MEDIUM,
                )
            for edit in edits:
                qname = edit.qualified_name
                param_resource = (
                    f"cad_revisions/{self.scope.task_id}/{self.assembly_id}/{edit.component}/{edit.parameter}"
                )
                edit_args = {
                    "component": edit.component,
                    "parameter": edit.parameter,
                    "target_value": edit.target_value,
                    "unit": edit.unit.value,
                }

                # Protected parameter strict denial (always highest priority)
                if qname in self.protected_parameters:
                    self._block(
                        tool_name=tool_name,
                        resource=param_resource,
                        operation="modify_parameter",
                        arguments=edit_args,
                        policy_name="cad_protected_parameter",
                        reasoning=f"Modification of protected datum parameter '{qname}' is strictly forbidden",
                        severity=Severity.CRITICAL,
                    )

                # Component ownership check
                if edit.component not in self.scope.allowed_components:
                    self._block(
                        tool_name=tool_name,
                        resource=param_resource,
                        operation="modify_parameter",
                        arguments=edit_args,
                        policy_name="cad_component_ownership",
                        reasoning=(
                            f"Component '{edit.component}' is outside owned allowed_components "
                            f"{self.scope.allowed_components}"
                        ),
                    )

                # Exact parameter allowlist check
                if qname not in self.scope.allowed_parameters:
                    self._block(
                        tool_name=tool_name,
                        resource=param_resource,
                        operation="modify_parameter",
                        arguments=edit_args,
                        policy_name="cad_parameter_allowlist",
                        reasoning=(
                            f"Parameter '{qname}' is not in allowed_parameters "
                            f"{self.scope.allowed_parameters}"
                        ),
                    )

                # Numeric bounds check
                if qname in self.parameter_bounds:
                    lo, hi = self.parameter_bounds[qname]
                    if not (lo - 1e-6 <= float(edit.target_value) <= hi + 1e-6):
                        self._block(
                            tool_name=tool_name,
                            resource=param_resource,
                            operation="modify_parameter",
                            arguments=edit_args,
                            policy_name="cad_parameter_bounds",
                            reasoning=(
                                f"Target value {edit.target_value} for '{qname}' violates bounds [{lo}, {hi}]"
                            ),
                        )

                # Pass through AgentGate PolicyEngine (Tier 1 scope + filesystem safety + rate limit)
                verdict = self._evaluate_via_agentgate(
                    tool_name=tool_name,
                    resource_path=param_resource,
                    operation="modify_parameter",
                    arguments=edit_args,
                )
                records_added.append(
                    self._record(
                        tool_name=tool_name,
                        resource=param_resource,
                        operation=operation,
                        arguments=edit_args,
                        verdict=verdict,
                    )
                )
            return records_added

        # 5. Non-edit tool invocation passed through AgentGate PolicyEngine
        verdict = self._evaluate_via_agentgate(
            tool_name=tool_name,
            resource_path=asm_resource,
            operation=operation,
            arguments=args,
        )
        records_added.append(
            self._record(
                tool_name=tool_name,
                resource=asm_resource,
                operation=operation,
                arguments=args,
                verdict=verdict,
            )
        )
        return records_added

    def verify_audit_chain(self) -> bool:
        """Verify tamper-evident SHA-256 hash chain across all authorization records."""
        expected_prev = "0" * 64
        for rec in self._records:
            if rec.prev_hash != expected_prev:
                return False
            recomputed = _canonical_record_hash(rec, expected_prev)
            if rec.entry_hash != recomputed:
                return False
            expected_prev = rec.entry_hash
        return True

    def export_audit_log(self) -> list[dict[str, Any]]:
        return [r.model_dump(mode="json") for r in self._records]
