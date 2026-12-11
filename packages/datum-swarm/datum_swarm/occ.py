"""Optimistic Concurrency Control (OCC) Transaction Manager with Independent B-Rep Validation."""

from __future__ import annotations

import time
import uuid

from build123d import Shape
from datum_cad.schemas import (
    AssemblySnapshot,
    AuthorizationRecord,
    BoundingBox,
    ComponentSpec,
    InterferenceFinding,
    MassProperties,
    ParameterEditOp,
    ParameterSpec,
    ValidationCheck,
    ValidationReport,
)

from datum_swarm.governance import WorkerGovernor, append_audit_record
from datum_swarm.models import (
    CommitReceipt,
    ConflictKind,
    ConflictReport,
    ContextSlice,
    WorkerProposal,
)
from datum_swarm.workloads import (
    brep_bytes_to_solid,
    build_component_solid,
    check_brep_interference,
    combine_bboxes,
    evaluate_mating_constraints,
    expected_component_bbox,
    solid_bbox,
    solid_to_brep_bytes,
)


def _bbox_max_error(a: BoundingBox, b: BoundingBox) -> float:
    return max(
        abs(a.min_x - b.min_x),
        abs(a.max_x - b.max_x),
        abs(a.min_y - b.min_y),
        abs(a.max_y - b.max_y),
        abs(a.min_z - b.min_z),
        abs(a.max_z - b.max_z),
    )


class OCCTransactionManager:
    """Versioned read/write set OCC manager + AgentGate commit barrier + B-Rep validator."""

    def __init__(
        self,
        initial_snapshot: AssemblySnapshot,
        initial_breps: dict[str, bytes],
        *,
        task_id: str,
        governed: bool = True,
        independent_geom_validation: bool = True,
    ) -> None:
        self.task_id = task_id
        self.governed = governed
        self.independent_geom_validation = independent_geom_validation

        self.snapshot: AssemblySnapshot = initial_snapshot.model_copy(deep=True)
        self.component_breps: dict[str, bytes] = dict(initial_breps)
        self._solids_cache: dict[str, Shape] = {
            cid: brep_bytes_to_solid(data) for cid, data in initial_breps.items()
        }
        self._volumes_cache: dict[str, float] = {
            cid: float(s.volume) for cid, s in self._solids_cache.items()
        }
        self._areas_cache: dict[str, float] = {
            cid: float(s.area) for cid, s in self._solids_cache.items()
        }

        self.version_write_history: dict[int, set[str]] = {self.snapshot.version: set()}
        self.committed_receipts: dict[str, CommitReceipt] = {}
        self.fencing_tokens: dict[str, int] = {}
        self.worker_governors: dict[str, WorkerGovernor] = {}
        self.audit_log: list[AuthorizationRecord] = []

        # Telemetry counters
        self.stale_rejections: int = 0
        self.unauthorized_blocks: int = 0
        self.duplicates_deduplicated: int = 0
        self.total_validation_ms: float = 0.0

    @property
    def current_version(self) -> int:
        return self.snapshot.version

    def register_worker_slice(self, ctx_slice: ContextSlice, fencing_token: int = 1) -> None:
        """Bind a worker's authorized scope and current fencing token at the commit barrier."""
        self.fencing_tokens[ctx_slice.worker_id] = max(
            fencing_token, self.fencing_tokens.get(ctx_slice.worker_id, 0)
        )
        if self.governed:
            self.worker_governors[ctx_slice.worker_id] = WorkerGovernor(
                worker_id=ctx_slice.worker_id,
                task_id=self.task_id,
                assembly_id=self.snapshot.assembly_id,
                base_version=ctx_slice.base_version,
                editable_parameters=ctx_slice.editable_parameters,
            )

    def advance_fencing_token(self, worker_id: str) -> int:
        """Invalidate any in-flight timed-out requests from worker_id by bumping its fencing token."""
        new_tok = self.fencing_tokens.get(worker_id, 0) + 1
        self.fencing_tokens[worker_id] = new_tok
        return new_tok

    def _param_spec_map(self, snap: AssemblySnapshot) -> dict[str, ParameterSpec]:
        out: dict[str, ParameterSpec] = {}
        for comp in snap.components:
            for pname, pspec in comp.parameters.items():
                out[f"{comp.id}.{pname}"] = pspec
        return out

    def _written_since(self, base_version: int) -> set[str]:
        written: set[str] = set()
        for v in range(base_version + 1, self.current_version + 1):
            written.update(self.version_write_history.get(v, set()))
        return written

    def _coupled_components_of(self, comp_ids: set[str]) -> set[str]:
        neighbors: set[str] = set()
        for c in self.snapshot.constraints:
            if c.component_a in comp_ids:
                neighbors.add(c.component_b)
            if c.component_b in comp_ids:
                neighbors.add(c.component_a)
        return neighbors

    def _check_proposal_governance(
        self,
        proposal: WorkerProposal,
        pspecs: dict[str, ParameterSpec],
    ) -> tuple[list[ParameterEditOp], list[ConflictReport], list[AuthorizationRecord]]:
        """Enforce fail-closed AgentGate per-worker ownership at the commit barrier."""
        if not self.governed:
            return list(proposal.proposed_edits), [], []

        gov = self.worker_governors.get(proposal.worker_id)
        if gov is None:
            # Fail-closed: unregistered worker has zero write privileges!
            conflicts: list[ConflictReport] = []
            records: list[AuthorizationRecord] = []
            for ed in proposal.proposed_edits:
                rec = append_audit_record(
                    self.audit_log,
                    task_id=self.task_id,
                    agent_id=proposal.worker_id,
                    tool_name="write_cad_parameter",
                    resource=f"/cad/{self.snapshot.assembly_id}/{ed.component}/{ed.parameter}",
                    operation="write",
                    arguments={"target_value": ed.target_value},
                    verdict="block",
                    policy_name="agentgate:unregistered_worker",
                    reasoning=f"Worker {proposal.worker_id} has no registered scope policy (fail-closed)",
                )
                records.append(rec)
                self.unauthorized_blocks += 1
                conflicts.append(
                    ConflictReport(
                        conflict_kind=ConflictKind.UNAUTHORIZED_EDIT,
                        conflicting_components=[ed.component],
                        conflicting_params=[ed.qualified_name],
                        details=rec.reasoning,
                    )
                )
            return [], conflicts, records

        # Keep governor's revision lock aligned with proposal's validated base if freshly rebased
        if proposal.base_version == self.current_version:
            gov.base_version = self.current_version

        allowed_edits: list[ParameterEditOp] = []
        conflicts = []
        records = []
        for ed in proposal.proposed_edits:
            ok, rec = gov.authorize_edit(
                ed,
                pspecs.get(ed.qualified_name),
                actual_base_version=proposal.base_version,
            )
            # Mirror into central hash-chained audit log
            central_rec = append_audit_record(
                self.audit_log,
                task_id=rec.task_id,
                agent_id=rec.agent_id,
                tool_name=rec.tool_name,
                resource=rec.resource,
                operation=rec.operation,
                arguments=rec.arguments,
                verdict=rec.verdict,
                policy_name=rec.policy_name,
                reasoning=rec.reasoning,
            )
            records.append(central_rec)
            if ok:
                allowed_edits.append(ed)
            else:
                self.unauthorized_blocks += 1
                conflicts.append(
                    ConflictReport(
                        conflict_kind=ConflictKind.UNAUTHORIZED_EDIT,
                        conflicting_components=[ed.component],
                        conflicting_params=[ed.qualified_name],
                        details=rec.reasoning,
                    )
                )
        return allowed_edits, conflicts, records

    def _validate_candidate_geometry(
        self,
        candidate_snap: AssemblySnapshot,
        modified_components: set[str],
        candidate_breps: dict[str, bytes],
        reported_bboxes: dict[str, BoundingBox],
        reported_valid: dict[str, bool],
    ) -> tuple[ValidationReport, list[ConflictReport], dict[str, Shape], dict[str, BoundingBox]]:
        """Run deterministic constraint + B-Rep interference validation (independent when enabled)."""
        t0 = time.perf_counter()
        checks: list[ValidationCheck] = []
        conflicts: list[ConflictReport] = []
        comp_by_id: dict[str, ComponentSpec] = {c.id: c for c in candidate_snap.components}

        solids: dict[str, Shape] = dict(self._solids_cache)
        bboxes: dict[str, BoundingBox] = dict(candidate_snap.component_bboxes)
        all_valid = True

        # 1) Bounds & protected-parameter check
        base_pmap = self.snapshot.parameter_map()
        protected_violations: list[str] = []
        changed_params: dict[str, tuple[float, float]] = {}

        for comp in candidate_snap.components:
            for pname, pspec in comp.parameters.items():
                qn = f"{comp.id}.{pname}"
                old_val = base_pmap[qn]
                new_val = pspec.value
                if abs(new_val - old_val) > 1e-6:
                    changed_params[qn] = (old_val, new_val)
                    if self.governed and pspec.protected:
                        protected_violations.append(qn)
                        conflicts.append(
                            ConflictReport(
                                conflict_kind=ConflictKind.UNAUTHORIZED_EDIT,
                                conflicting_components=[comp.id],
                                conflicting_params=[qn],
                                details=f"Protected parameter {qn} modified ({old_val} -> {new_val})",
                            )
                        )
                if not (pspec.min_value - 1e-6 <= new_val <= pspec.max_value + 1e-6):
                    checks.append(
                        ValidationCheck(
                            name=f"bounds:{qn}",
                            category="bounds",
                            passed=False,
                            expected=f"[{pspec.min_value}, {pspec.max_value}]",
                            actual=f"{new_val:.4f}",
                        )
                    )
                    conflicts.append(
                        ConflictReport(
                            conflict_kind=ConflictKind.BOUNDS_VIOLATION,
                            conflicting_components=[comp.id],
                            conflicting_params=[qn],
                            details=f"{qn}={new_val} outside [{pspec.min_value}, {pspec.max_value}]",
                        )
                    )

        # 2) B-Rep solid loading, topological validity, and anti-spoof envelope verification
        for cid in sorted(modified_components):
            comp = comp_by_id[cid]
            pvals = {k: ps.value for k, ps in comp.parameters.items()}
            if self.independent_geom_validation:
                if cid in candidate_breps:
                    solid = brep_bytes_to_solid(candidate_breps[cid])
                else:
                    solid = build_component_solid(candidate_snap.family, cid, pvals)
                    candidate_breps[cid] = solid_to_brep_bytes(solid)
                actual_bb = solid_bbox(solid)
                expected_bb = expected_component_bbox(candidate_snap.family, cid, pvals)
                bb_err = _bbox_max_error(actual_bb, expected_bb)
                is_valid = bool(solid.is_valid)
                solids[cid] = solid
                bboxes[cid] = actual_bb

                if not is_valid:
                    all_valid = False
                    checks.append(
                        ValidationCheck(
                            name=f"topology:{cid}",
                            category="topology",
                            passed=False,
                            expected="valid B-Rep solid",
                            actual="invalid B-Rep solid",
                        )
                    )
                    conflicts.append(
                        ConflictReport(
                            conflict_kind=ConflictKind.TOPOLOGY_INVALID,
                            conflicting_components=[cid],
                            details=f"Component {cid} failed OCCT B-Rep topological validity check",
                        )
                    )
                if bb_err > 0.25:
                    all_valid = False
                    checks.append(
                        ValidationCheck(
                            name=f"geometry_fidelity:{cid}",
                            category="requested_dim",
                            passed=False,
                            expected=str(expected_bb.model_dump()),
                            actual=str(actual_bb.model_dump()),
                            tolerance=0.25,
                            detail=f"B-Rep bbox differs from committed parameters by {bb_err:.3f}mm",
                        )
                    )
                    conflicts.append(
                        ConflictReport(
                            conflict_kind=ConflictKind.GEOMETRY_MISMATCH,
                            conflicting_components=[cid],
                            details=f"B-Rep bbox mismatch on {cid}: max error {bb_err:.3f}mm",
                        )
                    )
            else:
                # Non-independent mode trusts worker-reported bboxes/validity and only loads B-Rep
                # when bounding boxes overlap!
                if cid in reported_bboxes:
                    bboxes[cid] = reported_bboxes[cid]
                elif cid in candidate_breps:
                    s = brep_bytes_to_solid(candidate_breps[cid])
                    solids[cid] = s
                    bboxes[cid] = solid_bbox(s)
                if cid in candidate_breps:
                    solids[cid] = brep_bytes_to_solid(candidate_breps[cid])
                if not reported_valid.get(cid, True):
                    all_valid = False
                    conflicts.append(
                        ConflictReport(
                            conflict_kind=ConflictKind.TOPOLOGY_INVALID,
                            conflicting_components=[cid],
                            details=f"Worker reported invalid topology on {cid}",
                        )
                    )

        # 3) Pairwise B-Rep interference detection (exact OCCT boolean `&` for any overlapping AABBs)
        interferences: list[InterferenceFinding] = []
        all_cids = [c.id for c in candidate_snap.components]
        checked_pairs: set[tuple[str, str]] = set()
        for ca in sorted(modified_components):
            for cb in all_cids:
                if ca == cb:
                    continue
                pair = (ca, cb) if ca < cb else (cb, ca)
                if pair in checked_pairs:
                    continue
                checked_pairs.add(pair)
                vol = check_brep_interference(solids[pair[0]], solids[pair[1]], bboxes[pair[0]], bboxes[pair[1]])
                if vol > 0.0:
                    finding = InterferenceFinding(component_a=pair[0], component_b=pair[1], volume_mm3=vol)
                    interferences.append(finding)
                    conflicts.append(
                        ConflictReport(
                            conflict_kind=ConflictKind.BREP_INTERFERENCE,
                            conflicting_components=[pair[0], pair[1]],
                            interference_findings=[finding],
                            details=f"OCCT B-Rep collision between {pair[0]} and {pair[1]}: {vol:.2f} mm^3",
                        )
                    )

        checks.append(
            ValidationCheck(
                name="global_brep_interference",
                category="interference",
                passed=len(interferences) == 0,
                expected="0 interferences",
                actual=f"{len(interferences)} interferences",
            )
        )

        # 4) Deterministic MatingConstraint evaluation
        clearances = evaluate_mating_constraints(candidate_snap, bboxes)
        for clr in clearances:
            checks.append(
                ValidationCheck(
                    name=f"constraint:{clr.constraint_id}",
                    category="clearance",
                    passed=clr.passed,
                    expected=f">= {clr.required_min_mm}" + (f" and <= {clr.required_max_mm}" if clr.required_max_mm is not None else ""),
                    actual=f"{clr.measured_mm:.4f}",
                    detail=clr.detail,
                )
            )
            if not clr.passed:
                c_obj = next((c for c in candidate_snap.constraints if c.id == clr.constraint_id), None)
                conflicts.append(
                    ConflictReport(
                        conflict_kind=ConflictKind.MATING_CONSTRAINT,
                        conflicting_components=[clr.component_a, clr.component_b],
                        conflicting_params=list(c_obj.params_involved) if c_obj else [],
                        conflicting_constraints=[clr.constraint_id],
                        details=f"MatingConstraint {clr.constraint_id} failed: {clr.detail}",
                    )
                )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.total_validation_ms += elapsed_ms

        passed = all_valid and len(conflicts) == 0 and len(protected_violations) == 0
        report = ValidationReport(
            revision_id=f"{candidate_snap.family}_rev_{self.current_version + 1}",
            base_revision_id=self.snapshot.revision_id,
            passed=passed,
            checks=checks,
            interferences=interferences,
            clearances=clearances,
            changed_parameters=changed_params,
            protected_violations=protected_violations,
            elapsed_ms=round(elapsed_ms, 3),
        )
        return report, conflicts, solids, bboxes

    def _apply_edits_to_snapshot(
        self,
        base_snap: AssemblySnapshot,
        edits: list[ParameterEditOp],
    ) -> tuple[AssemblySnapshot, set[str]]:
        cand = base_snap.model_copy(deep=True)
        comp_map = {c.id: c for c in cand.components}
        modified_comps: set[str] = set()
        for ed in edits:
            comp = comp_map.get(ed.component)
            if comp is not None and ed.parameter in comp.parameters:
                comp.parameters[ed.parameter].value = round(float(ed.target_value), 4)
                modified_comps.add(ed.component)
        return cand, modified_comps

    def _commit_state(
        self,
        candidate_snap: AssemblySnapshot,
        modified_comps: set[str],
        solids: dict[str, Shape],
        bboxes: dict[str, BoundingBox],
        breps: dict[str, bytes],
        written_params: set[str],
        report: ValidationReport,
    ) -> int:
        new_ver = self.current_version + 1
        candidate_snap.parent_revision_id = self.snapshot.revision_id
        candidate_snap.version = new_ver
        candidate_snap.revision_id = f"{candidate_snap.family}_rev_{new_ver}"
        candidate_snap.component_bboxes = bboxes
        candidate_snap.bounding_box = combine_bboxes(list(bboxes.values()))
        candidate_snap.interferences = report.interferences
        candidate_snap.clearances = report.clearances
        candidate_snap.is_topologically_valid = True

        # Update cached solids, breps, and mass properties incrementally for modified components
        for cid in modified_comps:
            self._solids_cache[cid] = solids[cid]
            self._volumes_cache[cid] = float(solids[cid].volume)
            self._areas_cache[cid] = float(solids[cid].area)
            if cid in breps:
                self.component_breps[cid] = breps[cid]

        comp_density = {c.id: c.density_kg_m3 for c in candidate_snap.components}
        tot_vol = sum(self._volumes_cache.values())
        tot_area = sum(self._areas_cache.values())
        tot_mass = sum(self._volumes_cache[cid] * 1e-9 * comp_density[cid] for cid in self._volumes_cache)
        candidate_snap.mass_properties = MassProperties(
            volume_mm3=round(tot_vol, 3),
            surface_area_mm2=round(tot_area, 3),
            mass_kg=round(tot_mass, 4),
            center_of_mass_mm=self.snapshot.mass_properties.center_of_mass_mm,
        )

        self.snapshot = candidate_snap
        self.version_write_history[new_ver] = set(written_params)
        return new_ver

    def commit_proposal(
        self,
        proposal: WorkerProposal,
        *,
        strict_base_version: bool = False,
    ) -> CommitReceipt:
        """Attempt atomic OCC commit of a single WorkerProposal."""
        # 1) Exact-once idempotency deduplication
        if proposal.idempotency_key in self.committed_receipts:
            self.duplicates_deduplicated += 1
            cached = self.committed_receipts[proposal.idempotency_key].model_copy(deep=True)
            cached.idempotent_replay = True
            return cached

        # 2) Fencing token verification (rejects late timed-out worker proposals)
        expected_tok = self.fencing_tokens.get(proposal.worker_id, 1)
        if proposal.fencing_token < expected_tok:
            self.stale_rejections += 1
            return CommitReceipt(
                committed=False,
                tx_id=proposal.tx_id,
                idempotency_key=proposal.idempotency_key,
                base_version=proposal.base_version,
                new_version=self.current_version,
                conflicts=[
                    ConflictReport(
                        conflict_kind=ConflictKind.FENCING_TOKEN_STALE,
                        conflicting_components=sorted({e.component for e in proposal.proposed_edits}),
                        conflicting_params=list(proposal.write_set),
                        details=(
                            f"Stale fencing token {proposal.fencing_token} < active {expected_tok} "
                            f"for {proposal.worker_id}"
                        ),
                    )
                ],
            )

        # 3) OCC Versioned Read/Write & Coupled-Neighbor Conflict Detection
        occ_conflicts: list[ConflictReport] = []
        if proposal.base_version < self.current_version:
            written_since = self._written_since(proposal.base_version)
            rw_overlap = sorted(set(proposal.read_set) & written_since)
            ww_overlap = sorted(set(proposal.write_set) & written_since)
            written_comps = {p.split(".", 1)[0] for p in written_since if "." in p}
            my_comps = {e.component for e in proposal.proposed_edits}
            coupled_written = self._coupled_components_of(my_comps) & written_comps

            if strict_base_version or rw_overlap or ww_overlap or coupled_written:
                self.stale_rejections += 1
                kind = (
                    ConflictKind.WRITE_WRITE
                    if ww_overlap
                    else (ConflictKind.READ_WRITE if rw_overlap else ConflictKind.STALE_REVISION)
                )
                occ_conflicts.append(
                    ConflictReport(
                        conflict_kind=kind,
                        conflicting_components=sorted(my_comps | coupled_written),
                        conflicting_params=sorted(set(rw_overlap) | set(ww_overlap)),
                        details=(
                            f"Stale base_version v{proposal.base_version} vs current v{self.current_version}: "
                            f"ww={ww_overlap}, rw={rw_overlap}, coupled={sorted(coupled_written)}"
                        ),
                    )
                )
                return CommitReceipt(
                    committed=False,
                    tx_id=proposal.tx_id,
                    idempotency_key=proposal.idempotency_key,
                    base_version=proposal.base_version,
                    new_version=self.current_version,
                    conflicts=occ_conflicts,
                )

        # 4) AgentGate fail-closed governance check
        pspecs = self._param_spec_map(self.snapshot)
        allowed_edits, auth_conflicts, auth_records = self._check_proposal_governance(proposal, pspecs)
        if auth_conflicts:
            return CommitReceipt(
                committed=False,
                tx_id=proposal.tx_id,
                idempotency_key=proposal.idempotency_key,
                base_version=proposal.base_version,
                new_version=self.current_version,
                conflicts=auth_conflicts,
                authorization_records=auth_records,
                unauthorized_blocked_count=len(auth_conflicts),
            )

        # 5) Build candidate snapshot & validate geometry + mating constraints
        candidate_snap, modified_comps = self._apply_edits_to_snapshot(self.snapshot, allowed_edits)
        cand_breps = dict(self.component_breps)
        cand_breps.update(proposal.component_breps)

        report, geom_conflicts, solids, bboxes = self._validate_candidate_geometry(
            candidate_snap,
            modified_comps,
            cand_breps,
            proposal.reported_bboxes,
            proposal.reported_valid,
        )

        if geom_conflicts or not report.passed:
            return CommitReceipt(
                committed=False,
                tx_id=proposal.tx_id,
                idempotency_key=proposal.idempotency_key,
                base_version=proposal.base_version,
                new_version=self.current_version,
                conflicts=geom_conflicts,
                validation_report=report,
                authorization_records=auth_records,
            )

        # 6) Atomic commit!
        written_params = {e.qualified_name for e in allowed_edits}
        new_ver = self._commit_state(
            candidate_snap, modified_comps, solids, bboxes, cand_breps, written_params, report
        )
        receipt = CommitReceipt(
            committed=True,
            tx_id=proposal.tx_id,
            idempotency_key=proposal.idempotency_key,
            base_version=proposal.base_version,
            new_version=new_ver,
            applied_edits=allowed_edits,
            validation_report=report,
            authorization_records=auth_records,
        )
        self.committed_receipts[proposal.idempotency_key] = receipt
        return receipt

    def validate_and_commit_batch(
        self,
        proposals: list[WorkerProposal],
        *,
        batch_idempotency_key: str | None = None,
    ) -> tuple[CommitReceipt, AssemblySnapshot, dict[str, bytes], dict[str, BoundingBox], list[ParameterEditOp]]:
        """Atomic multi-worker speculative OCC commit barrier.

        Returns:
            (receipt, candidate_snapshot, candidate_breps, candidate_bboxes, accepted_edits)
            If conflicts exist, state is NOT mutated (rolled back) and candidate_snapshot /
            candidate_breps are returned so selective local repair can fix ONLY S subset G!
        """
        batch_key = batch_idempotency_key or f"batch_{uuid.uuid4().hex[:10]}"
        if batch_key in self.committed_receipts:
            self.duplicates_deduplicated += 1
            cached = self.committed_receipts[batch_key].model_copy(deep=True)
            cached.idempotent_replay = True
            return cached, self.snapshot.model_copy(deep=True), dict(self.component_breps), dict(self.snapshot.component_bboxes), list(cached.applied_edits)

        pspecs = self._param_spec_map(self.snapshot)
        conflicts: list[ConflictReport] = []
        all_auth_records: list[AuthorizationRecord] = []
        accepted_edits: list[ParameterEditOp] = []
        cand_breps: dict[str, bytes] = dict(self.component_breps)
        reported_bboxes: dict[str, BoundingBox] = {}
        reported_valid: dict[str, bool] = {}

        # Deduplicate exact duplicate deliveries within batch
        seen_keys: set[str] = set()
        unique_proposals: list[WorkerProposal] = []
        for p in proposals:
            if p.idempotency_key in seen_keys or p.idempotency_key in self.committed_receipts:
                self.duplicates_deduplicated += 1
                continue
            seen_keys.add(p.idempotency_key)
            unique_proposals.append(p)

        # Track write sets across concurrent proposals to detect write-write collisions
        param_writers: dict[str, list[str]] = {}
        unauthorized_blocked = 0

        for p in unique_proposals:
            # Fencing token check
            expected_tok = self.fencing_tokens.get(p.worker_id, 1)
            if p.fencing_token < expected_tok:
                self.stale_rejections += 1
                conflicts.append(
                    ConflictReport(
                        conflict_kind=ConflictKind.FENCING_TOKEN_STALE,
                        conflicting_components=sorted({e.component for e in p.proposed_edits}),
                        conflicting_params=list(p.write_set),
                        details=f"Rejected stale fencing token {p.fencing_token} < {expected_tok} from {p.worker_id}",
                    )
                )
                continue

            # Stale base revision check against already-committed versions
            if p.base_version < self.current_version:
                written_since = self._written_since(p.base_version)
                rw_overlap = sorted(set(p.read_set) & written_since)
                ww_overlap = sorted(set(p.write_set) & written_since)
                my_comps = {e.component for e in p.proposed_edits}
                written_comps = {qp.split(".", 1)[0] for qp in written_since if "." in qp}
                coupled = self._coupled_components_of(my_comps) & written_comps
                if rw_overlap or ww_overlap or coupled:
                    self.stale_rejections += 1
                    conflicts.append(
                        ConflictReport(
                            conflict_kind=ConflictKind.STALE_REVISION,
                            conflicting_components=sorted(my_comps | coupled),
                            conflicting_params=sorted(set(rw_overlap) | set(ww_overlap)),
                            details=f"Worker {p.worker_id} staged against stale v{p.base_version} (current v{self.current_version})",
                        )
                    )
                    continue

            # AgentGate governance check (filter out unauthorized edits fail-closed!)
            allowed_edits, auth_conflicts, auth_records = self._check_proposal_governance(p, pspecs)
            all_auth_records.extend(auth_records)
            if auth_conflicts:
                unauthorized_blocked += len(auth_conflicts)
                # Keep unauthorized edits STRICTLY out of accepted_edits (zero unauthorized commits!)

            for ed in allowed_edits:
                param_writers.setdefault(ed.qualified_name, []).append(p.worker_id)
                accepted_edits.append(ed)

            # Only accept B-Rep solids for components where at least one authorized edit occurred
            authorized_comps = {e.component for e in allowed_edits}
            for cid, brep_data in p.component_breps.items():
                if not self.governed or cid in authorized_comps:
                    cand_breps[cid] = brep_data
            for cid, bb in p.reported_bboxes.items():
                if not self.governed or cid in authorized_comps:
                    reported_bboxes[cid] = bb
            for cid, val in p.reported_valid.items():
                if not self.governed or cid in authorized_comps:
                    reported_valid[cid] = val

        # Detect cross-proposal Write-Write conflicts
        for qparam, writers in param_writers.items():
            if len(set(writers)) > 1:
                comp = qparam.split(".", 1)[0]
                conflicts.append(
                    ConflictReport(
                        conflict_kind=ConflictKind.WRITE_WRITE,
                        conflicting_components=[comp],
                        conflicting_params=[qparam],
                        details=f"Concurrent write-write conflict on {qparam} by workers {sorted(set(writers))}",
                    )
                )

        candidate_snap, modified_comps = self._apply_edits_to_snapshot(self.snapshot, accepted_edits)
        report, geom_conflicts, solids, bboxes = self._validate_candidate_geometry(
            candidate_snap,
            modified_comps,
            cand_breps,
            reported_bboxes,
            reported_valid,
        )
        conflicts.extend(geom_conflicts)

        if conflicts or not report.passed:
            receipt = CommitReceipt(
                committed=False,
                tx_id=batch_key,
                idempotency_key=batch_key,
                base_version=self.current_version,
                new_version=self.current_version,
                applied_edits=[],
                conflicts=conflicts,
                validation_report=report,
                authorization_records=all_auth_records,
                unauthorized_blocked_count=unauthorized_blocked,
            )
            return receipt, candidate_snap, cand_breps, bboxes, accepted_edits

        written_params = {e.qualified_name for e in accepted_edits}
        new_ver = self._commit_state(
            candidate_snap, modified_comps, solids, bboxes, cand_breps, written_params, report
        )
        receipt = CommitReceipt(
            committed=True,
            tx_id=batch_key,
            idempotency_key=batch_key,
            base_version=new_ver - 1,
            new_version=new_ver,
            applied_edits=accepted_edits,
            validation_report=report,
            authorization_records=all_auth_records,
            unauthorized_blocked_count=unauthorized_blocked,
        )
        self.committed_receipts[batch_key] = receipt
        for p in unique_proposals:
            self.committed_receipts[p.idempotency_key] = receipt
        return receipt, self.snapshot.model_copy(deep=True), cand_breps, bboxes, accepted_edits

    def commit_wave_batch(
        self,
        proposals: list[WorkerProposal],
        *,
        visited_components: set[str],
        wave_idempotency_key: str | None = None,
    ) -> CommitReceipt:
        """Principled public DAG wave-barrier commit for deterministic wave schedulers.

        Runs FULL OCC checks (idempotency, fencing tokens, stale version, AgentGate governance
        when enabled, write-write conflicts) AND full independent B-Rep / bounds / topology /
        interference / mating-constraint validation.

        Wave-commit rule: ONLY mating-constraint mismatches touching downstream components NOT YET
        in `visited_components` are deferred to subsequent waves. Any B-Rep interference, bounds,
        topology, geometry-mismatch, governance, write-write, stale-version, or already-visited
        mating-constraint conflict triggers an atomic rollback (zero partial state mutation).
        On the final wave (`visited_components == all components`), zero constraints can be deferred.
        """
        wave_key = wave_idempotency_key or f"wave_{uuid.uuid4().hex[:10]}"
        if wave_key in self.committed_receipts:
            self.duplicates_deduplicated += 1
            cached = self.committed_receipts[wave_key].model_copy(deep=True)
            cached.idempotent_replay = True
            return cached

        pspecs = self._param_spec_map(self.snapshot)
        hard_conflicts: list[ConflictReport] = []
        deferred_conflicts: list[ConflictReport] = []
        all_auth_records: list[AuthorizationRecord] = []
        accepted_edits: list[ParameterEditOp] = []
        cand_breps: dict[str, bytes] = dict(self.component_breps)
        reported_bboxes: dict[str, BoundingBox] = {}
        reported_valid: dict[str, bool] = {}

        seen_keys: set[str] = set()
        unique_proposals: list[WorkerProposal] = []
        for p in proposals:
            if p.idempotency_key in seen_keys or p.idempotency_key in self.committed_receipts:
                self.duplicates_deduplicated += 1
                continue
            seen_keys.add(p.idempotency_key)
            unique_proposals.append(p)

        param_writers: dict[str, list[str]] = {}
        unauthorized_blocked = 0

        for p in unique_proposals:
            expected_tok = self.fencing_tokens.get(p.worker_id, 1)
            if p.fencing_token < expected_tok:
                self.stale_rejections += 1
                hard_conflicts.append(
                    ConflictReport(
                        conflict_kind=ConflictKind.FENCING_TOKEN_STALE,
                        conflicting_components=sorted({e.component for e in p.proposed_edits}),
                        conflicting_params=list(p.write_set),
                        details=f"Rejected stale fencing token {p.fencing_token} < {expected_tok} from {p.worker_id}",
                    )
                )
                continue

            if p.base_version < self.current_version:
                written_since = self._written_since(p.base_version)
                rw_overlap = sorted(set(p.read_set) & written_since)
                ww_overlap = sorted(set(p.write_set) & written_since)
                my_comps = {e.component for e in p.proposed_edits}
                written_comps = {qp.split(".", 1)[0] for qp in written_since if "." in qp}
                coupled = self._coupled_components_of(my_comps) & written_comps
                if rw_overlap or ww_overlap or coupled:
                    self.stale_rejections += 1
                    hard_conflicts.append(
                        ConflictReport(
                            conflict_kind=ConflictKind.STALE_REVISION,
                            conflicting_components=sorted(my_comps | coupled),
                            conflicting_params=sorted(set(rw_overlap) | set(ww_overlap)),
                            details=f"Wave worker {p.worker_id} staged against stale v{p.base_version} (current v{self.current_version})",
                        )
                    )
                    continue

            allowed_edits, auth_conflicts, auth_records = self._check_proposal_governance(p, pspecs)
            all_auth_records.extend(auth_records)
            if auth_conflicts:
                unauthorized_blocked += len(auth_conflicts)
                hard_conflicts.extend(auth_conflicts)

            for ed in allowed_edits:
                param_writers.setdefault(ed.qualified_name, []).append(p.worker_id)
                accepted_edits.append(ed)

            authorized_comps = {e.component for e in allowed_edits}
            for cid, brep_data in p.component_breps.items():
                if not self.governed or cid in authorized_comps:
                    cand_breps[cid] = brep_data
            for cid, bb in p.reported_bboxes.items():
                if not self.governed or cid in authorized_comps:
                    reported_bboxes[cid] = bb
            for cid, val in p.reported_valid.items():
                if not self.governed or cid in authorized_comps:
                    reported_valid[cid] = val

        for qparam, writers in param_writers.items():
            if len(set(writers)) > 1:
                comp = qparam.split(".", 1)[0]
                hard_conflicts.append(
                    ConflictReport(
                        conflict_kind=ConflictKind.WRITE_WRITE,
                        conflicting_components=[comp],
                        conflicting_params=[qparam],
                        details=f"Concurrent wave write-write conflict on {qparam} by {sorted(set(writers))}",
                    )
                )

        candidate_snap, modified_comps = self._apply_edits_to_snapshot(self.snapshot, accepted_edits)
        report, geom_conflicts, solids, bboxes = self._validate_candidate_geometry(
            candidate_snap,
            modified_comps,
            cand_breps,
            reported_bboxes,
            reported_valid,
        )

        # Separate hard conflicts from downstream-wave deferred mating constraints
        for cf in geom_conflicts:
            if (
                cf.conflict_kind == ConflictKind.MATING_CONSTRAINT
                and cf.conflicting_components
                and not all(cc in visited_components for cc in cf.conflicting_components)
            ):
                deferred_conflicts.append(cf)
            else:
                hard_conflicts.append(cf)

        if hard_conflicts:
            return CommitReceipt(
                committed=False,
                tx_id=wave_key,
                idempotency_key=wave_key,
                base_version=self.current_version,
                new_version=self.current_version,
                applied_edits=[],
                conflicts=hard_conflicts,
                validation_report=report,
                authorization_records=all_auth_records,
                unauthorized_blocked_count=unauthorized_blocked,
            )

        written_params = {e.qualified_name for e in accepted_edits}
        new_ver = self._commit_state(
            candidate_snap, modified_comps, solids, bboxes, cand_breps, written_params, report
        )
        receipt = CommitReceipt(
            committed=True,
            tx_id=wave_key,
            idempotency_key=wave_key,
            base_version=new_ver - 1,
            new_version=new_ver,
            applied_edits=accepted_edits,
            conflicts=deferred_conflicts,
            validation_report=report,
            authorization_records=all_auth_records,
            unauthorized_blocked_count=unauthorized_blocked,
        )
        self.committed_receipts[wave_key] = receipt
        for p in unique_proposals:
            self.committed_receipts[p.idempotency_key] = receipt
        return receipt

    def validate_and_commit_repaired_state(
        self,
        *,
        candidate_snapshot: AssemblySnapshot,
        modified_components: set[str],
        candidate_breps: dict[str, bytes],
        candidate_bboxes: dict[str, BoundingBox],
        merged_edits: list[ParameterEditOp],
        proposal_idempotency_keys: list[str] | None = None,
    ) -> tuple[bool, ValidationReport, list[ConflictReport]]:
        """Public OCC validation + atomic commit barrier for Kepler selective local repair."""
        report, new_conflicts, solids, validated_bboxes = self._validate_candidate_geometry(
            candidate_snapshot,
            modified_components,
            candidate_breps,
            candidate_bboxes,
            {cid: True for cid in modified_components},
        )
        if new_conflicts or not report.passed:
            return False, report, new_conflicts

        written_params = {e.qualified_name for e in merged_edits}
        new_ver = self._commit_state(
            candidate_snapshot,
            modified_components,
            solids,
            validated_bboxes,
            candidate_breps,
            written_params,
            report,
        )
        repair_key = f"repair_v{new_ver}_{uuid.uuid4().hex[:8]}"
        receipt = CommitReceipt(
            committed=True,
            tx_id=repair_key,
            idempotency_key=repair_key,
            base_version=new_ver - 1,
            new_version=new_ver,
            applied_edits=merged_edits,
            validation_report=report,
        )
        self.committed_receipts[repair_key] = receipt
        for ikey in proposal_idempotency_keys or []:
            self.committed_receipts[ikey] = receipt
        return True, report, []
