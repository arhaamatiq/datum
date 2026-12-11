"""Real multi-process OpenCASCADE worker pool and shared parametric CAD worker solver.

Both sequential and parallel baselines invoke the EXACT same `solve_context_slice`
function and real `build123d` OCCT solid builder (no artificial delays or weakening).
"""

from __future__ import annotations

import atexit
import os
import sys
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any, Self

from datum_cad.schemas import (
    AuthorizationRecord,
    BoundingBox,
    ComponentSpec,
    ParameterEditOp,
)

from datum_swarm.governance import WorkerGovernor
from datum_swarm.models import (
    ContextSlice,
    EditDirective,
    WorkerExecutionConfig,
    WorkerProposal,
)
from datum_swarm.workloads import (
    build_component_solid,
    solid_bbox,
    solid_to_brep_bytes,
)


def _worker_process_init(packages_root: str) -> None:
    """Initialize spawned OS worker process path and pre-load OpenCASCADE + AgentGate libraries once."""
    root = Path(packages_root)
    for sub in ("datum-cad", "datum-swarm"):
        p = str(root / sub)
        if p not in sys.path:
            sys.path.insert(0, p)
    # Pre-load OCCT boolean, fillet, and B-Rep serialization libraries + AgentGate once per worker
    import io

    from build123d import Box, Cylinder, export_brep, fillet

    from datum_swarm.governance import register_cad_tools

    register_cad_tools()
    solid = Box(12.0, 12.0, 12.0) - Cylinder(2.5, 16.0)
    solid = fillet(list(solid.edges())[:2], 0.5)
    buf = io.BytesIO()
    export_brep(solid, buf)


def _worker_warmup_occt() -> int:
    """Tiny real OCCT solid op ensuring every worker process finishes library init before timing."""
    from build123d import Box, Cylinder

    _ = (Box(12.0, 12.0, 12.0) - Cylinder(2.5, 16.0)).volume
    return os.getpid()


def _clamp(val: float, lo: float, hi: float) -> float:
    return round(max(lo, min(hi, val)), 4)


def solve_context_slice(
    ctx_slice: ContextSlice,
    exec_cfg: WorkerExecutionConfig,
    *,
    fencing_token: int = 1,
    injected_unauthorized: list[EditDirective] | None = None,
    inject_crash: bool = False,
    crash_components: set[str] | None = None,
    inject_timeout: bool = False,
    tx_id_override: str | None = None,
    llm_callback: Callable[[ContextSlice], tuple[list[ParameterEditOp], int, float]] | None = None,
) -> WorkerProposal:
    """Execute one worker partition's CAD edits + real OpenCASCADE 3D B-Rep rebuilds.

    Runs identically whether called in-process (sequential_single_agent) or inside an
    isolated OS worker process via ProcessPoolExecutor.
    """
    t0 = time.perf_counter()
    tx_id = tx_id_override or f"tx_{ctx_slice.worker_id}_{uuid.uuid4().hex[:8]}"
    idempotency_key = f"{ctx_slice.task_id}:{ctx_slice.worker_id}:v{ctx_slice.base_version}:{tx_id}"

    owned_map: dict[str, ComponentSpec] = {c.id: c.model_copy(deep=True) for c in ctx_slice.owned_components}
    read_set: set[str] = set()
    write_set: set[str] = set()
    proposed_by_qname: dict[str, ParameterEditOp] = {}

    # Optional LLM-backed worker hook (with token & latency telemetry)
    llm_tokens_used = ctx_slice.routed_tokens
    llm_latency_ms = 0.0
    if exec_cfg.llm_mode and llm_callback is not None:
        llm_ops, tok_used, lat_ms = llm_callback(ctx_slice)
        llm_tokens_used = tok_used
        llm_latency_ms = lat_ms
        for op in llm_ops:
            proposed_by_qname[op.qualified_name] = op
            write_set.add(op.qualified_name)
    else:
        # Deterministic constraint-aware parametric solver (shared across all baselines!)
        # 1) Track read-only boundary parameters visible in this slice
        contract_keys: set[str] = set()
        for qparam in ctx_slice.readonly_boundary_params:
            if qparam.startswith("__contract__"):
                contract_keys.add(qparam[len("__contract__"):])
            elif ".__bbox_" not in qparam:
                read_set.add(qparam)

        # 2) Apply assigned directives sorted by descending priority int so lower int
        #    (priority=1 primary) overwrites secondary (priority=2) on the same parameter.
        prio_for_qname: dict[str, int] = {}
        sorted_dirs = sorted(ctx_slice.assigned_directives, key=lambda d: (-d.priority, d.request_id))
        for d in sorted_dirs:
            comp = owned_map.get(d.component)
            if comp is None or d.parameter not in comp.parameters:
                continue
            ps = comp.parameters[d.parameter]
            read_set.add(d.qualified_name)
            if ps.protected:
                continue
            val = _clamp(d.target_value, ps.min_value, ps.max_value)
            ps.value = val
            prio_for_qname[d.qualified_name] = min(prio_for_qname.get(d.qualified_name, 999), d.priority)
            proposed_by_qname[d.qualified_name] = ParameterEditOp(
                component=d.component,
                parameter=d.parameter,
                target_value=val,
                reason=d.reason or f"Directive {d.request_id}",
            )
            write_set.add(d.qualified_name)

        # 3) Local constraint propagation strictly within this worker's visible context slice
        #    (internal edges + read-only boundary contract)
        def get_param_val(qname: str) -> float | None:
            comp_id, pname = qname.split(".", 1)
            if comp_id in owned_map and pname in owned_map[comp_id].parameters:
                read_set.add(qname)
                return owned_map[comp_id].parameters[pname].value
            if qname in ctx_slice.readonly_boundary_params:
                read_set.add(qname)
                return ctx_slice.readonly_boundary_params[qname]
            return None

        # Multi-pass local propagation (converges in <=3 passes over local owned components)
        no_prio = 999
        for _ in range(3):
            changed_local = False
            for c in ctx_slice.boundary_constraints:
                if c.kind in ("bolt_pattern_match", "flange_flush") and len(c.params_involved) >= 2:
                    qa, qb = c.params_involved[0], c.params_involved[1]
                    va, vb = get_param_val(qa), get_param_val(qb)
                    if va is None or vb is None or abs(va - vb) <= c.tolerance_mm:
                        continue
                    ca, pa = qa.split(".", 1)
                    cb, pb = qb.split(".", 1)
                    a_owned = ca in owned_map
                    b_owned = cb in owned_map

                    if a_owned and b_owned:
                        # Both owned by this worker: lower priority int (1=primary) propagates over secondary/undirected
                        pa_prio = prio_for_qname.get(qa, no_prio)
                        pb_prio = prio_for_qname.get(qb, no_prio)
                        if pa_prio <= pb_prio and not owned_map[cb].parameters[pb].protected:
                            ps_b = owned_map[cb].parameters[pb]
                            nv = _clamp(va, ps_b.min_value, ps_b.max_value)
                            if abs(nv - ps_b.value) > 1e-5:
                                ps_b.value = nv
                                prio_for_qname[qb] = pa_prio
                                proposed_by_qname[qb] = ParameterEditOp(
                                    component=cb, parameter=pb, target_value=nv, reason=f"Propagate {c.id}"
                                )
                                write_set.add(qb)
                                changed_local = True
                        elif not owned_map[ca].parameters[pa].protected:
                            ps_a = owned_map[ca].parameters[pa]
                            nv = _clamp(vb, ps_a.min_value, ps_a.max_value)
                            if abs(nv - ps_a.value) > 1e-5:
                                ps_a.value = nv
                                prio_for_qname[qa] = pb_prio
                                proposed_by_qname[qa] = ParameterEditOp(
                                    component=ca, parameter=pa, target_value=nv, reason=f"Propagate {c.id}"
                                )
                                write_set.add(qa)
                                changed_local = True
                    elif a_owned and not b_owned:
                        # Align owned side to external read-only boundary ONLY if external side is an
                        # active changed boundary contract AND owned side has no explicit directive
                        if qb in contract_keys and qa not in prio_for_qname and not owned_map[ca].parameters[pa].protected:
                            ps_a = owned_map[ca].parameters[pa]
                            nv = _clamp(vb, ps_a.min_value, ps_a.max_value)
                            if abs(nv - ps_a.value) > 1e-5:
                                ps_a.value = nv
                                prio_for_qname[qa] = 10
                                proposed_by_qname[qa] = ParameterEditOp(
                                    component=ca, parameter=pa, target_value=nv, reason=f"Align boundary {c.id}"
                                )
                                write_set.add(qa)
                                changed_local = True
                    elif (
                        b_owned
                        and not a_owned
                        and qa in contract_keys
                        and qb not in prio_for_qname
                        and not owned_map[cb].parameters[pb].protected
                    ):
                        ps_b = owned_map[cb].parameters[pb]
                        nv = _clamp(va, ps_b.min_value, ps_b.max_value)
                        if abs(nv - ps_b.value) > 1e-5:
                            ps_b.value = nv
                            prio_for_qname[qb] = 10
                            proposed_by_qname[qb] = ParameterEditOp(
                                component=cb, parameter=pb, target_value=nv, reason=f"Align boundary {c.id}"
                            )
                            write_set.add(qb)
                            changed_local = True

                elif c.kind == "shaft_bore_clearance" and len(c.params_involved) >= 2:
                    qbore, qshaft = c.params_involved[0], c.params_involved[1]
                    vbore, vshaft = get_param_val(qbore), get_param_val(qshaft)
                    if vbore is None or vshaft is None:
                        continue
                    clr = vbore - vshaft
                    max_clr = c.max_clearance_mm if c.max_clearance_mm is not None else float("inf")
                    if c.min_clearance_mm <= clr <= max_clr:
                        continue
                    nominal = (c.min_clearance_mm + c.max_clearance_mm) / 2.0 if c.max_clearance_mm else c.min_clearance_mm + 0.15
                    cbore, pbore = qbore.split(".", 1)
                    cshaft, pshaft = qshaft.split(".", 1)
                    bore_prio = prio_for_qname.get(qbore, no_prio)
                    shaft_prio = prio_for_qname.get(qshaft, no_prio)
                    if (
                        cbore in owned_map
                        and not owned_map[cbore].parameters[pbore].protected
                        and (qbore not in prio_for_qname or shaft_prio <= bore_prio)
                    ):
                        ps_bore = owned_map[cbore].parameters[pbore]
                        nv = _clamp(vshaft + nominal, ps_bore.min_value, ps_bore.max_value)
                        if abs(nv - ps_bore.value) > 1e-5:
                            ps_bore.value = nv
                            proposed_by_qname[qbore] = ParameterEditOp(
                                component=cbore, parameter=pbore, target_value=nv, reason=f"Maintain clearance {c.id}"
                            )
                            write_set.add(qbore)
                            changed_local = True
                    elif (
                        cshaft in owned_map
                        and not owned_map[cshaft].parameters[pshaft].protected
                        and bore_prio < shaft_prio
                    ):
                        ps_shaft = owned_map[cshaft].parameters[pshaft]
                        nv = _clamp(vbore - nominal, ps_shaft.min_value, ps_shaft.max_value)
                        if abs(nv - ps_shaft.value) > 1e-5:
                            ps_shaft.value = nv
                            proposed_by_qname[qshaft] = ParameterEditOp(
                                component=cshaft, parameter=pshaft, target_value=nv, reason=f"Maintain clearance {c.id}"
                            )
                            write_set.add(qshaft)
                            changed_local = True
            if not changed_local:
                break

    # 4) Handle any injected unauthorized edit attempts (testing AgentGate fail-closed governance!)
    candidate_ops = list(proposed_by_qname.values())
    if injected_unauthorized:
        for ud in injected_unauthorized:
            candidate_ops.append(
                ParameterEditOp(
                    component=ud.component,
                    parameter=ud.parameter,
                    target_value=ud.target_value,
                    reason=ud.reason or "Injected unauthorized edit",
                )
            )
            write_set.add(ud.qualified_name)

    # 5) Real AgentGate fail-closed enforcement inside the worker when governed=True
    auth_records: list[AuthorizationRecord] = []
    blocked_unauth: list[str] = []
    approved_ops: list[ParameterEditOp] = []

    if exec_cfg.governed:
        governor = WorkerGovernor(
            worker_id=ctx_slice.worker_id,
            task_id=ctx_slice.task_id,
            assembly_id=ctx_slice.assembly_id,
            base_version=ctx_slice.base_version,
            editable_parameters=ctx_slice.editable_parameters,
        )
        for op in candidate_ops:
            comp = owned_map.get(op.component)
            pspec = comp.parameters.get(op.parameter) if comp is not None else None
            ok, rec = governor.authorize_edit(op, pspec, actual_base_version=ctx_slice.base_version)
            auth_records.append(rec)
            if ok:
                approved_ops.append(op)
            else:
                blocked_unauth.append(op.qualified_name)
                write_set.discard(op.qualified_name)
    else:
        approved_ops = candidate_ops

    # Apply approved ops cleanly to local component specs (only for owned components we can rebuild)
    modified_owned_comps: set[str] = set()
    for op in approved_ops:
        if op.component in owned_map and op.parameter in owned_map[op.component].parameters:
            owned_map[op.component].parameters[op.parameter].value = op.target_value
            modified_owned_comps.add(op.component)

    # 6) REAL OpenCASCADE (build123d) 3D B-Rep solid rebuilds for every modified owned component!
    t_occt = time.perf_counter()
    component_breps: dict[str, bytes] = {}
    reported_bboxes: dict[str, BoundingBox] = {}
    reported_volumes: dict[str, float] = {}
    reported_valid: dict[str, bool] = {}

    sorted_mod_comps = sorted(modified_owned_comps)
    crash_targets = set(crash_components or set())
    for idx_c, cid in enumerate(sorted_mod_comps):
        comp = owned_map[cid]
        pvals = {k: ps.value for k, ps in comp.parameters.items()}
        solid = build_component_solid(ctx_slice.assembly_family, cid, pvals)
        component_breps[cid] = solid_to_brep_bytes(solid)
        reported_bboxes[cid] = solid_bbox(solid)
        reported_volumes[cid] = round(float(solid.volume), 3)
        reported_valid[cid] = bool(solid.is_valid)

        # Deterministic mid-rebuild crash: pays REAL OCCT compute up through the crashing part
        # before aborting (so serial retries lose real progress while parallel isolates blast radius!)
        if inject_crash and (cid in crash_targets or (not crash_targets and idx_c == 0)):
            occt_ms = (time.perf_counter() - t_occt) * 1000.0
            total_ms = (time.perf_counter() - t0) * 1000.0
            return WorkerProposal(
                tx_id=tx_id,
                idempotency_key=idempotency_key,
                worker_id=ctx_slice.worker_id,
                fencing_token=fencing_token,
                base_version=ctx_slice.base_version,
                status="crashed",
                error=f"Simulated worker crash on {ctx_slice.worker_id} during OCCT rebuild of {cid}",
                worker_elapsed_ms=round(total_ms, 3),
                occt_rebuild_ms=round(occt_ms, 3),
            )

    if inject_crash:
        occt_ms = (time.perf_counter() - t_occt) * 1000.0
        total_ms = (time.perf_counter() - t0) * 1000.0
        return WorkerProposal(
            tx_id=tx_id,
            idempotency_key=idempotency_key,
            worker_id=ctx_slice.worker_id,
            fencing_token=fencing_token,
            base_version=ctx_slice.base_version,
            status="crashed",
            error=f"Simulated worker crash on {ctx_slice.worker_id} during OCCT rebuild",
            worker_elapsed_ms=round(total_ms, 3),
            occt_rebuild_ms=round(occt_ms, 3),
        )

    occt_ms = (time.perf_counter() - t_occt) * 1000.0
    total_ms = (time.perf_counter() - t0) * 1000.0

    # For timeout injection, return the REAL computed edits & B-Reps with status="timeout" so:
    # (1) real OCCT compute is paid, and (2) late-arriving stale-token proposals carry genuine edits!
    status = "timeout" if inject_timeout else "ok"
    error_msg = (
        f"Simulated RPC timeout on {ctx_slice.worker_id} (fencing_token={fencing_token})"
        if inject_timeout
        else ""
    )

    return WorkerProposal(
        tx_id=tx_id,
        idempotency_key=idempotency_key,
        worker_id=ctx_slice.worker_id,
        fencing_token=fencing_token,
        base_version=ctx_slice.base_version,
        read_set=sorted(read_set),
        write_set=sorted(write_set),
        proposed_edits=approved_ops,
        component_breps=component_breps,
        reported_bboxes=reported_bboxes,
        reported_volumes=reported_volumes,
        reported_valid=reported_valid,
        worker_elapsed_ms=round(total_ms, 3),
        occt_rebuild_ms=round(occt_ms, 3),
        llm_tokens_used=llm_tokens_used,
        llm_latency_ms=round(llm_latency_ms, 3),
        authorization_records=auth_records,
        blocked_unauthorized=blocked_unauth,
        status=status,
        error=error_msg,
    )


def _execute_worker_task_pack(pack: dict[str, Any]) -> WorkerProposal:
    """Top-level picklable entrypoint for ProcessPoolExecutor workers."""
    return solve_context_slice(
        pack["ctx_slice"],
        pack["exec_cfg"],
        fencing_token=pack.get("fencing_token", 1),
        injected_unauthorized=pack.get("injected_unauthorized"),
        inject_crash=pack.get("inject_crash", False),
        crash_components=pack.get("crash_components"),
        inject_timeout=pack.get("inject_timeout", False),
        tx_id_override=pack.get("tx_id_override"),
    )


def _rebuild_component_pack(pack: tuple[str, str, dict[str, float]]) -> tuple[str, bytes, BoundingBox]:
    """Top-level picklable entrypoint for parallel OCCT solid rebuild during selective repair."""
    family, cid, pvals = pack
    solid = build_component_solid(family, cid, pvals)
    return cid, solid_to_brep_bytes(solid), solid_bbox(solid)


class WorkerPoolManager:
    """Manages warm multi-process ProcessPoolExecutors for genuine multi-core OCCT execution."""

    def __init__(self) -> None:
        self._pools: dict[int, ProcessPoolExecutor] = {}
        self._packages_root = str(Path(__file__).resolve().parents[2])
        atexit.register(self.shutdown)

    def get_pool(self, num_workers: int) -> ProcessPoolExecutor:
        w = max(1, int(num_workers))
        if w not in self._pools:
            pool = ProcessPoolExecutor(
                max_workers=w,
                initializer=_worker_process_init,
                initargs=(self._packages_root,),
            )
            # Warm up all w worker processes concurrently so OCCT C++ dynamic libs load once
            futs = [pool.submit(_worker_warmup_occt) for _ in range(w * 2)]
            for f in futs:
                f.result()
            self._pools[w] = pool
        return self._pools[w]

    def execute_parallel(
        self,
        num_workers: int,
        task_packs: list[dict[str, Any]],
    ) -> list[WorkerProposal]:
        """Dispatch task_packs across real OS worker processes (or in-process when num_workers == 1)."""
        if not task_packs:
            return []
        if num_workers <= 1 or len(task_packs) == 1:
            return [_execute_worker_task_pack(p) for p in task_packs]
        pool = self.get_pool(num_workers)
        futures = [pool.submit(_execute_worker_task_pack, pack) for pack in task_packs]
        return [f.result() for f in futures]

    def rebuild_components_parallel(
        self,
        num_workers: int,
        packs: list[tuple[str, str, dict[str, float]]],
    ) -> list[tuple[str, bytes, BoundingBox]]:
        """Rebuild a small set of OCCT components in parallel using the warm pool."""
        if not packs:
            return []
        if num_workers <= 1 or len(packs) == 1:
            return [_rebuild_component_pack(p) for p in packs]
        pool = self.get_pool(num_workers)
        futures = [pool.submit(_rebuild_component_pack, pack) for pack in packs]
        return [f.result() for f in futures]

    def shutdown(self) -> None:
        for pool in list(self._pools.values()):
            with suppress(RuntimeError, OSError):
                pool.shutdown(wait=True, cancel_futures=True)
        self._pools.clear()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.shutdown()
