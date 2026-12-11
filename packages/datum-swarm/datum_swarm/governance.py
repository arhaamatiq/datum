"""Fail-closed per-worker CAD ownership enforcement via real AgentGate + hash-chained audit log."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import agentgate
from agentgate import PolicyEngine, VerdictType, agent_context
from agentgate.models import ScopePolicy, ToolCall
from datum_cad.schemas import AuthorizationRecord, ParameterEditOp, ParameterSpec

_TOOLS_REGISTERED = False


def register_cad_tools() -> None:
    """Register canonical CAD tool actions with AgentGate's static classifier."""
    global _TOOLS_REGISTERED
    if _TOOLS_REGISTERED:
        return
    agentgate.register_tools(
        {
            "write_cad_parameter": {"action_type": "write", "resource_key": "path"},
            "read_cad_component": {"action_type": "read", "resource_key": "path"},
            "stage_cad_revision": {"action_type": "write", "resource_key": "path"},
            "delete_cad_component": {"action_type": "delete", "resource_key": "path"},
        }
    )
    _TOOLS_REGISTERED = True


def cad_param_resource_path(assembly_id: str, component_id: str, parameter_name: str) -> str:
    """Canonical absolute AgentGate resource path preventing sibling/prefix collisions."""
    return f"/cad/{assembly_id}/{component_id}/{parameter_name}"


def cad_revision_resource_path(assembly_id: str, base_version: int) -> str:
    return f"/cad/{assembly_id}/revision/{base_version}"


def _compute_record_hash(record: AuthorizationRecord) -> str:
    payload = {
        "prev_hash": record.prev_hash,
        "task_id": record.task_id,
        "agent_id": record.agent_id,
        "tool_name": record.tool_name,
        "resource": record.resource,
        "operation": record.operation,
        "arguments": record.arguments,
        "verdict": record.verdict,
        "policy_name": record.policy_name,
        "reasoning": record.reasoning,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def append_audit_record(
    audit_log: list[AuthorizationRecord],
    *,
    task_id: str,
    agent_id: str,
    tool_name: str,
    resource: str,
    operation: str,
    arguments: dict[str, Any],
    verdict: str,
    policy_name: str,
    reasoning: str,
) -> AuthorizationRecord:
    """Append a tamper-evident SHA-256 hash-chained AuthorizationRecord."""
    prev_hash = audit_log[-1].entry_hash if audit_log else "0" * 64
    rec = AuthorizationRecord(
        task_id=task_id,
        agent_id=agent_id,
        tool_name=tool_name,
        resource=resource,
        operation=operation,
        arguments=arguments,
        verdict=verdict,
        policy_name=policy_name,
        reasoning=reasoning,
        prev_hash=prev_hash,
    )
    rec.entry_hash = _compute_record_hash(rec)
    audit_log.append(rec)
    return rec


def verify_audit_chain(records: list[AuthorizationRecord]) -> bool:
    """Cryptographically verify the hash chain across all AuthorizationRecords."""
    expected_prev = "0" * 64
    for rec in records:
        if rec.prev_hash != expected_prev:
            return False
        if _compute_record_hash(rec) != rec.entry_hash:
            return False
        expected_prev = rec.entry_hash
    return True


class WorkerGovernor:
    """Fail-closed AgentGate policy enforcer scoped to one worker's owned editable parameters."""

    def __init__(
        self,
        *,
        worker_id: str,
        task_id: str,
        assembly_id: str,
        base_version: int,
        editable_parameters: list[str],
        rate_limit: int = 10_000,
    ) -> None:
        register_cad_tools()
        self.worker_id = worker_id
        self.task_id = task_id
        self.assembly_id = assembly_id
        self.base_version = base_version
        self.editable_parameters = set(editable_parameters)

        allowed_resources = [
            cad_param_resource_path(assembly_id, qp.split(".", 1)[0], qp.split(".", 1)[1])
            for qp in sorted(self.editable_parameters)
            if "." in qp
        ]
        allowed_resources.append(cad_revision_resource_path(assembly_id, base_version))

        self.scope_policy = ScopePolicy(
            task=f"Worker {worker_id} scoped CAD edits for task {task_id} at rev v{base_version}",
            allowed_resources=allowed_resources,
            allowed_operations=["read", "write"],
            deny_operations=["delete", "execute", "destructive"],
        )
        self.engine = PolicyEngine(scope=self.scope_policy, rate_limit=rate_limit)
        self.audit_log: list[AuthorizationRecord] = []

    def authorize_edit(
        self,
        edit: ParameterEditOp,
        param_spec: ParameterSpec | None,
        *,
        actual_base_version: int | None = None,
    ) -> tuple[bool, AuthorizationRecord]:
        """Evaluate a parameter write edit fail-closed through AgentGate + bounds/protected checks."""
        resource = cad_param_resource_path(self.assembly_id, edit.component, edit.parameter)
        args = {
            "path": resource,
            "component": edit.component,
            "parameter": edit.parameter,
            "target_value": edit.target_value,
        }

        # 1) Base revision lock check
        if actual_base_version is not None and actual_base_version != self.base_version:
            rec = append_audit_record(
                self.audit_log,
                task_id=self.task_id,
                agent_id=self.worker_id,
                tool_name="write_cad_parameter",
                resource=resource,
                operation="write",
                arguments=args,
                verdict="block",
                policy_name="revision_lock",
                reasoning=f"Revision mismatch: worker scoped to v{self.base_version}, actual v{actual_base_version}",
            )
            return False, rec

        # 2) Real AgentGate PolicyEngine fail-closed evaluation
        tc = ToolCall(tool_name="write_cad_parameter", arguments=args)
        with agent_context(agent_id=self.worker_id, task_id=self.task_id):
            verdict = self.engine.evaluate_full(tc)

        if verdict.action != VerdictType.ALLOW:
            rec = append_audit_record(
                self.audit_log,
                task_id=self.task_id,
                agent_id=self.worker_id,
                tool_name="write_cad_parameter",
                resource=resource,
                operation="write",
                arguments=args,
                verdict="block",
                policy_name=f"agentgate:{verdict.policy_name}",
                reasoning=verdict.reasoning,
            )
            return False, rec

        # 3) Explicit CAD protected-parameter & legal bounds invariants (defense in depth)
        if param_spec is None:
            rec = append_audit_record(
                self.audit_log,
                task_id=self.task_id,
                agent_id=self.worker_id,
                tool_name="write_cad_parameter",
                resource=resource,
                operation="write",
                arguments=args,
                verdict="block",
                policy_name="cad_unknown_parameter",
                reasoning=f"Parameter {edit.qualified_name} does not exist in assembly schema",
            )
            return False, rec

        if param_spec.protected:
            rec = append_audit_record(
                self.audit_log,
                task_id=self.task_id,
                agent_id=self.worker_id,
                tool_name="write_cad_parameter",
                resource=resource,
                operation="write",
                arguments=args,
                verdict="block",
                policy_name="cad_protected_parameter",
                reasoning=f"Parameter {edit.qualified_name} is marked protected",
            )
            return False, rec

        if not (param_spec.min_value - 1e-6 <= edit.target_value <= param_spec.max_value + 1e-6):
            rec = append_audit_record(
                self.audit_log,
                task_id=self.task_id,
                agent_id=self.worker_id,
                tool_name="write_cad_parameter",
                resource=resource,
                operation="write",
                arguments=args,
                verdict="block",
                policy_name="cad_parameter_bounds",
                reasoning=(
                    f"Value {edit.target_value} outside legal bounds "
                    f"[{param_spec.min_value}, {param_spec.max_value}] for {edit.qualified_name}"
                ),
            )
            return False, rec

        rec = append_audit_record(
            self.audit_log,
            task_id=self.task_id,
            agent_id=self.worker_id,
            tool_name="write_cad_parameter",
            resource=resource,
            operation="write",
            arguments=args,
            verdict="allow",
            policy_name=f"agentgate:{verdict.policy_name}",
            reasoning="Authorized by AgentGate scope policy and CAD bounds verification",
        )
        return True, rec

    def authorize_tool_call(
        self,
        *,
        tool_name: str,
        resource: str,
        operation: str,
        arguments: dict[str, Any] | None = None,
    ) -> tuple[bool, AuthorizationRecord]:
        """Evaluate an arbitrary CAD tool call (e.g. delete_cad_component) fail-closed via AgentGate."""
        args = {"path": resource, **(arguments or {})}
        tc = ToolCall(tool_name=tool_name, arguments=args)
        with agent_context(agent_id=self.worker_id, task_id=self.task_id):
            verdict = self.engine.evaluate_full(tc)

        allowed = verdict.action == VerdictType.ALLOW
        rec = append_audit_record(
            self.audit_log,
            task_id=self.task_id,
            agent_id=self.worker_id,
            tool_name=tool_name,
            resource=resource,
            operation=operation,
            arguments=args,
            verdict="allow" if allowed else "block",
            policy_name=f"agentgate:{verdict.policy_name}",
            reasoning=verdict.reasoning,
        )
        return allowed, rec
