"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  GitBranch,
  History,
  Lock,
  Plus,
  Radio,
  RotateCcw,
  Shield,
  ShieldCheck,
  SlidersHorizontal,
  XCircle,
} from "lucide-react";
import type {
  AssemblySummaryItem,
  AuditEventRow,
  AuditSummaryRow,
  ChangeRequestRow,
  ComponentItem,
  DependencyEdgeItem,
  ExecutionRunRow,
  ParameterDiffRow,
  RevisionLineageItem,
  ValidationCheckRow,
} from "@/lib/types";
import { useAppDispatch, useAppSelector } from "@/store/hooks";
import {
  resetChecklist,
  setActiveAssembly,
  setAuditVerdictFilter,
  setReviewerComment,
  setRevisionPair,
  toggleChecklistItem,
  toggleOnlyChangedParams,
  toggleOnlyFailedChecks,
  toggleOnlyProtectedParams,
  ReviewChecklist,
} from "@/store/reviewSlice";
import { seedWorkerLanes } from "@/store/executionSlice";
import CadViewport3D from "./CadViewport3D";
import ImpactGraphPanel from "./ImpactGraphPanel";
import ChangeRequestModal from "./ChangeRequestModal";

type ActiveTab = "params" | "validation" | "impact" | "audit" | "execution";

interface AssemblyDetailViewProps {
  assemblyIdOrSlug: string;
}

export default function AssemblyDetailView({
  assemblyIdOrSlug,
}: AssemblyDetailViewProps) {
  const searchParams = useSearchParams();
  const initialCandidateParam = searchParams.get("candidate");

  const dispatch = useAppDispatch();
  const review = useAppSelector((s) => s.review);
  const execution = useAppSelector((s) => s.execution);

  const [activeTab, setActiveTab] = useState<ActiveTab>("params");
  const [assembly, setAssembly] = useState<AssemblySummaryItem | null>(null);
  const [components, setComponents] = useState<ComponentItem[]>([]);
  const [dependencies, setDependencies] = useState<DependencyEdgeItem[]>([]);
  const [revisions, setRevisions] = useState<RevisionLineageItem[]>([]);
  const [changeRequests, setChangeRequests] = useState<ChangeRequestRow[]>([]);
  const [runs, setRuns] = useState<ExecutionRunRow[]>([]);

  const [paramDiffs, setParamDiffs] = useState<ParameterDiffRow[]>([]);
  const [validations, setValidations] = useState<ValidationCheckRow[]>([]);
  const [auditSummary, setAuditSummary] = useState<AuditSummaryRow[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEventRow[]>([]);
  const [chainValid, setChainValid] = useState<{
    valid: boolean;
    checkedCount: number;
    reason: string | null;
  }>({ valid: true, checkedCount: 0, reason: null });

  const [loading, setLoading] = useState(true);
  const [actionBusy, setActionBusy] = useState(false);
  const [feedback, setFeedback] = useState<{
    type: "success" | "warning" | "error";
    text: string;
  } | null>(null);
  const [showCrModal, setShowCrModal] = useState(false);
  const [restoreTargetId, setRestoreTargetId] = useState<string>("");

  const loadAssembly = useCallback(
    async (preferCandidateId?: string | null) => {
      setLoading(true);
      try {
        const res = await fetch(
          `/api/assemblies/${encodeURIComponent(assemblyIdOrSlug)}?limit=30`
        );
        const data = await res.json();
        if (!res.ok) {
          setFeedback({ type: "error", text: data.error ?? "Assembly not found" });
          setLoading(false);
          return;
        }

        const asm = data.assembly as AssemblySummaryItem;
        const revList = (data.revisions ?? []) as RevisionLineageItem[];
        setAssembly(asm);
        setComponents(data.components ?? []);
        setDependencies(data.dependencies ?? []);
        setRevisions(revList);
        setChangeRequests(data.change_requests ?? []);
        setRuns(data.execution_runs ?? []);
        dispatch(setActiveAssembly(asm.id));

        const chosenCand =
          (preferCandidateId &&
            revList.find((r) => r.revision_id === preferCandidateId)) ||
          revList.find(
            (r) =>
              r.status === "staged" ||
              r.status === "pending_review" ||
              r.status === "rework_requested"
          ) ||
          revList[0] ||
          null;

        const chosenBase =
          (chosenCand?.parent_revision_id &&
            revList.find((r) => r.revision_id === chosenCand.parent_revision_id)) ||
          revList.find((r) => r.revision_id === asm.current_revision_id) ||
          revList[revList.length - 1] ||
          null;

        dispatch(
          setRevisionPair({
            baseId: chosenBase?.revision_id ?? null,
            candidateId: chosenCand?.revision_id ?? null,
          })
        );

        // Seed worker lane preview from latest execution run if SSE stream hasn't pushed any yet
        const latestRun = (data.execution_runs ?? [])[0] as
          | ExecutionRunRow
          | undefined;
        if (latestRun) {
          const laneStatus: "completed" | "blocked" | "running" | "unavailable" =
            latestRun.status === "completed" || latestRun.status === "succeeded"
              ? "completed"
              : latestRun.status === "runner_unavailable"
              ? "unavailable"
              : latestRun.status === "validation_failed" ||
                latestRun.status === "failed"
              ? "blocked"
              : "running";
          const laneProgress =
            laneStatus === "completed"
              ? 100
              : laneStatus === "unavailable"
              ? 0
              : laneStatus === "blocked"
              ? 100
              : 50;
          const lanes = Array.from(
            { length: Math.max(1, latestRun.agent_count) },
            (_, idx) => ({
              workerId: `worker-${idx + 1}`,
              subgraph:
                (data.components?.[idx]?.component_key as string | undefined) ??
                `subgraph-${idx + 1}`,
              status: laneStatus,
              progress: laneProgress,
              currentOp:
                laneStatus === "completed"
                  ? `OCC merged cleanly (${latestRun.wall_clock_ms}ms)`
                  : laneStatus === "unavailable"
                  ? latestRun.error_message ??
                    "CAD runner unavailable — no geometry executed"
                  : latestRun.error_message ?? "Validation check failed",
              conflictsRepaired: 0,
              updatedAt: latestRun.finished_at ?? latestRun.started_at,
            })
          );
          dispatch(seedWorkerLanes(lanes));
        }

        // Default restore target: latest previously-committed/superseded revision
        const priorCommitted =
          revList.find(
            (r) =>
              (r.status === "committed" || r.status === "superseded") &&
              r.revision_id !== asm.current_revision_id
          ) ??
          revList.find(
            (r) => r.status === "committed" || r.status === "superseded"
          );
        if (priorCommitted) {
          setRestoreTargetId(priorCommitted.revision_id);
        }
      } finally {
        setLoading(false);
      }
    },
    [assemblyIdOrSlug, dispatch]
  );

  useEffect(() => {
    loadAssembly(initialCandidateParam);
  }, [loadAssembly, initialCandidateParam]);

  // Fetch diff & audit whenever candidate revision or verdict filter changes
  const loadCandidateDetails = useCallback(async () => {
    const candId = review.candidateRevisionId;
    if (!candId) return;

    const [diffRes, auditRes] = await Promise.all([
      fetch(`/api/revisions/${candId}/diff`).then((r) => r.json()),
      fetch(
        `/api/revisions/${candId}/audit?verdict=${encodeURIComponent(
          review.auditVerdictFilter
        )}&limit=50`
      ).then((r) => r.json()),
    ]);

    setParamDiffs(diffRes.parameter_diffs ?? []);
    setValidations(diffRes.validations ?? []);
    setAuditSummary(auditRes.summary ?? []);
    setAuditEvents(auditRes.events ?? []);
    if (auditRes.chain_verification) {
      setChainValid(auditRes.chain_verification);
    }
  }, [review.candidateRevisionId, review.auditVerdictFilter]);

  useEffect(() => {
    loadCandidateDetails();
  }, [loadCandidateDetails, execution.lastEventId]);

  const activeCandidate =
    revisions.find((r) => r.revision_id === review.candidateRevisionId) ?? null;

  async function submitDecision(
    decision: "approved" | "rejected" | "rework_requested"
  ) {
    if (!assembly || !activeCandidate) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const resp = await fetch(
        `/api/revisions/${activeCandidate.revision_id}/decision`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            decision,
            expected_version: assembly.current_version,
            comment: review.reviewerComment,
          }),
        }
      );
      const data = await resp.json();
      if (!resp.ok) {
        setFeedback({
          type: "error",
          text:
            resp.status === 409
              ? `Optimistic Concurrency Conflict (409): ${data.error}`
              : resp.status === 403
              ? `Role Guard (403): ${data.error}`
              : data.error ?? "Action failed",
        });
        return;
      }

      setFeedback({
        type: "success",
        text:
          decision === "approved"
            ? `Atomically committed revision as head v${data.committed?.new_version} (audit + outbox persisted).`
            : `Recorded ${decision.replace(/_/g, " ")} decision in ledger.`,
      });
      dispatch(resetChecklist());
      await loadAssembly(activeCandidate.revision_id);
      await loadCandidateDetails();
    } finally {
      setActionBusy(false);
    }
  }

  async function handleRestore() {
    if (!assembly || !restoreTargetId) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const resp = await fetch(`/api/assemblies/${assembly.id}/restore`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          target_revision_id: restoreTargetId,
          comment:
            review.reviewerComment || "Atomic rollback via Engineering Console",
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setFeedback({
          type: "error",
          text:
            resp.status === 403
              ? `Role Guard (403): ${data.error}`
              : data.error ?? "Restore failed",
        });
        return;
      }
      setFeedback({
        type: "success",
        text: `Atomically restored assembly head to revision ${restoreTargetId.slice(
          0,
          8
        )} (now v${data.restored?.new_version}).`,
      });
      await loadAssembly(restoreTargetId);
      await loadCandidateDetails();
    } finally {
      setActionBusy(false);
    }
  }

  const displayedParams = paramDiffs.filter((p) => {
    if (review.onlyChangedParams && !p.is_changed) return false;
    if (review.onlyProtectedParams && !p.is_protected) return false;
    return true;
  });

  const displayedChecks = validations.filter((v) =>
    review.onlyFailedChecks ? !v.passed : true
  );

  const checklistItems: { key: keyof ReviewChecklist; label: string }[] = [
    { key: "geometryVerified", label: "3D diff visually inspected" },
    { key: "clearancesChecked", label: "Clearances & clashes reviewed" },
    { key: "protectedDimsIntact", label: "Protected datums untouched" },
    { key: "auditChainValid", label: "AgentGate audit chain verified" },
  ];

  const isReviewer = review.sessionRole === "reviewer";
  const canCommitCandidate =
    activeCandidate &&
    activeCandidate.status !== "committed" &&
    activeCandidate.status !== "rejected";

  if (loading && !assembly) {
    return (
      <div className="rounded-lg border border-border-subtle bg-surface-1 p-12 text-center text-sm text-slate-400">
        Loading assembly geometry, parameter diffs, and audit lineage...
      </div>
    );
  }

  if (!assembly) {
    return (
      <div className="space-y-4">
        <Link
          href="/"
          className="inline-flex items-center gap-1.5 text-xs text-cyan-400 hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" /> Back to Review Queue
        </Link>
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-6 text-sm text-rose-200">
          Assembly not found.
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-5 pb-24">
      {/* Top Breadcrumb & Assembly Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link
            href="/"
            className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-cyan-300"
          >
            <ArrowLeft className="h-3.5 w-3.5" /> Review Queue
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-semibold tracking-tight text-slate-50">
              {assembly.name}
            </h1>
            <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 font-mono text-xs text-emerald-300">
              HEAD v{assembly.current_version}
            </span>
            <span className="rounded border border-border-strong bg-surface-2 px-2 py-0.5 font-mono text-[11px] uppercase text-slate-300">
              {assembly.backend}
            </span>
            <span className="font-mono text-xs text-slate-500">
              {assembly.family}
            </span>
          </div>
        </div>

        {/* Revision Pair Selectors & Actions */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-1 px-2.5 py-1.5">
            <span className="text-slate-400">Base:</span>
            <select
              value={review.baseRevisionId ?? ""}
              onChange={(e) =>
                dispatch(
                  setRevisionPair({
                    baseId: e.target.value,
                    candidateId: review.candidateRevisionId,
                  })
                )
              }
              className="bg-transparent font-mono text-sky-300 focus:outline-none"
            >
              {revisions.map((r) => (
                <option
                  key={r.revision_id}
                  value={r.revision_id}
                  className="bg-surface-1 text-slate-100"
                >
                  v{r.version} ({r.status}) {r.is_current_head ? "★ HEAD" : ""}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-1 px-2.5 py-1.5">
            <span className="text-slate-400">Candidate:</span>
            <select
              value={review.candidateRevisionId ?? ""}
              onChange={(e) =>
                dispatch(
                  setRevisionPair({
                    baseId: review.baseRevisionId,
                    candidateId: e.target.value,
                  })
                )
              }
              className="bg-transparent font-mono text-emerald-300 focus:outline-none"
            >
              {revisions.map((r) => (
                <option
                  key={r.revision_id}
                  value={r.revision_id}
                  className="bg-surface-1 text-slate-100"
                >
                  v{r.version} ({r.status}) {r.revision_id.slice(0, 6)}
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={() => setShowCrModal(true)}
            className="flex items-center gap-1.5 rounded-md bg-cyan-600 px-3 py-1.5 font-medium text-white hover:bg-cyan-500"
          >
            <Plus className="h-3.5 w-3.5" />
            New Change Request
          </button>
        </div>
      </div>

      {/* Feedback Banner */}
      {feedback && (
        <div
          className={`flex items-center justify-between rounded-lg border px-4 py-2.5 text-xs ${
            feedback.type === "success"
              ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-200"
              : feedback.type === "warning"
              ? "border-amber-500/50 bg-amber-500/15 text-amber-200"
              : "border-rose-500/40 bg-rose-500/15 text-rose-200"
          }`}
        >
          <span>{feedback.text}</span>
          <button
            type="button"
            onClick={() => setFeedback(null)}
            className="ml-4 underline opacity-80 hover:opacity-100"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Main Split Grid: 3D Viewport + Tabbed Engineering Analysis */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        {/* Left Column: 3D Before/After Viewport + Lineage Table */}
        <div className="space-y-4 xl:col-span-5">
          <CadViewport3D
            baseRevisionId={review.baseRevisionId}
            candidateRevisionId={review.candidateRevisionId}
            interferenceCount={activeCandidate?.interference_count ?? 0}
            volumeDeltaMm3={Number(activeCandidate?.volume_delta_mm3 ?? 0)}
            massDeltaKg={Number(activeCandidate?.mass_delta_kg ?? 0)}
            assemblyName={assembly.name}
          />

          {/* Revision Lineage Summary (v_revision_lineage_summary) */}
          <div className="rounded-lg border border-border-subtle bg-surface-1 overflow-hidden">
            <div className="flex items-center justify-between border-b border-border-subtle bg-surface-2 px-3 py-2 text-xs">
              <span className="flex items-center gap-1.5 font-medium text-slate-200">
                <History className="h-3.5 w-3.5 text-cyan-400" />
                Revision Lineage (v_revision_lineage_summary)
              </span>
              <span className="font-mono text-[10px] text-slate-400">
                {revisions.length} revisions
              </span>
            </div>
            <div className="max-h-56 divide-y divide-border-subtle overflow-y-auto text-xs">
              {revisions.map((r) => {
                const selected = r.revision_id === review.candidateRevisionId;
                return (
                  <div
                    key={r.revision_id}
                    onClick={() =>
                      dispatch(
                        setRevisionPair({
                          baseId: r.parent_revision_id ?? review.baseRevisionId,
                          candidateId: r.revision_id,
                        })
                      )
                    }
                    className={`flex cursor-pointer items-center justify-between px-3 py-2 transition ${
                      selected
                        ? "bg-cyan-500/10 border-l-2 border-l-cyan-400"
                        : "hover:bg-surface-2"
                    }`}
                  >
                    <div>
                      <div className="flex items-center gap-2 font-mono">
                        <span className="font-semibold text-slate-100">
                          v{r.version}
                        </span>
                        <span className="text-[10px] uppercase text-slate-400">
                          {r.status}
                        </span>
                        {r.is_current_head && (
                          <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[9px] text-emerald-300">
                            HEAD
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-400 truncate max-w-[260px]">
                        {r.change_request_title ?? `Baseline (${r.created_by})`}
                      </div>
                    </div>
                    <div className="text-right font-mono text-[11px] tabular-nums">
                      <div
                        className={
                          r.validation_passed
                            ? "text-emerald-300"
                            : "text-rose-300"
                        }
                      >
                        {r.passed_checks}/{r.total_checks} checks
                      </div>
                      <div className="text-[10px] text-slate-500">
                        Δ{Number(r.mass_delta_kg) >= 0 ? "+" : ""}
                        {Number(r.mass_delta_kg).toFixed(2)} kg
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* Right Column: Engineering Inspection Tabs */}
        <div className="xl:col-span-7 flex flex-col rounded-lg border border-border-subtle bg-surface-1 overflow-hidden">
          <div className="flex flex-wrap items-center gap-1 border-b border-border-subtle bg-surface-2 px-3 py-2 text-xs">
            {(
              [
                {
                  id: "params",
                  label: `Parameter Diff (${paramDiffs.filter((p) => p.is_changed).length})`,
                  icon: SlidersHorizontal,
                },
                {
                  id: "validation",
                  label: `Validation (${validations.filter((v) => v.passed).length}/${validations.length})`,
                  icon: CheckCircle2,
                },
                {
                  id: "impact",
                  label: `Impact Tree (${components.length})`,
                  icon: GitBranch,
                },
                {
                  id: "audit",
                  label: `AgentGate Audit (${auditEvents.length})`,
                  icon: Shield,
                },
                {
                  id: "execution",
                  label: `Live Swarm (${execution.workerLanes.length})`,
                  icon: Radio,
                },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
                    activeTab === tab.id
                      ? "bg-surface-3 text-cyan-200 border border-cyan-500/40"
                      : "text-slate-400 hover:bg-surface-3/50 hover:text-slate-200 border border-transparent"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </div>

          <div className="flex-1 p-4 overflow-x-auto">
            {/* TAB 1: Parameter Diff (v_parameter_diff_report) */}
            {activeTab === "params" && (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => dispatch(toggleOnlyChangedParams())}
                      className={`rounded border px-2.5 py-1 transition ${
                        review.onlyChangedParams
                          ? "border-cyan-500/50 bg-cyan-500/15 text-cyan-200"
                          : "border-border-subtle bg-surface-2 text-slate-400"
                      }`}
                    >
                      Changed Only
                    </button>
                    <button
                      type="button"
                      onClick={() => dispatch(toggleOnlyProtectedParams())}
                      className={`rounded border px-2.5 py-1 transition ${
                        review.onlyProtectedParams
                          ? "border-amber-500/50 bg-amber-500/15 text-amber-200"
                          : "border-border-subtle bg-surface-2 text-slate-400"
                      }`}
                    >
                      Protected Datums Only
                    </button>
                  </div>
                  <span className="font-mono text-[11px] text-slate-500">
                    view: v_parameter_diff_report
                  </span>
                </div>

                <div className="overflow-x-auto rounded-lg border border-border-subtle">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-surface-2 text-[11px] uppercase tracking-wider text-slate-400">
                      <tr>
                        <th className="px-3 py-2">Component · Parameter</th>
                        <th className="px-3 py-2 text-right">Before</th>
                        <th className="px-3 py-2 text-right">After</th>
                        <th className="px-3 py-2 text-right">Delta</th>
                        <th className="px-3 py-2">Bounds</th>
                        <th className="px-3 py-2">Policy</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border-subtle">
                      {displayedParams.map((p) => (
                        <tr
                          key={p.qualified_name}
                          className={
                            p.protected_violated
                              ? "bg-rose-500/10"
                              : p.is_changed
                              ? "bg-cyan-500/5"
                              : ""
                          }
                        >
                          <td className="px-3 py-2">
                            <div className="font-mono font-medium text-slate-100">
                              {p.qualified_name}
                            </div>
                            <div className="text-[10px] text-slate-500">
                              {p.owner_group}
                              {p.native_dim_name ? ` · SW: ${p.native_dim_name}` : ""}
                            </div>
                          </td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums text-slate-400">
                            {p.before_value !== null
                              ? `${p.before_value.toFixed(2)} ${p.unit}`
                              : "—"}
                          </td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums font-medium text-slate-100">
                            {p.after_value.toFixed(2)} {p.unit}
                          </td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums">
                            {p.is_changed ? (
                              <span
                                className={
                                  p.delta_value > 0
                                    ? "text-emerald-300"
                                    : "text-amber-300"
                                }
                              >
                                {p.delta_value > 0 ? "+" : ""}
                                {p.delta_value.toFixed(2)} {p.unit}
                              </span>
                            ) : (
                              <span className="text-slate-600">0.00</span>
                            )}
                          </td>
                          <td className="px-3 py-2 font-mono text-[11px] tabular-nums text-slate-400">
                            [{p.min_value}, {p.max_value}]
                            {!p.within_bounds && (
                              <span className="ml-1 text-rose-400">OUT</span>
                            )}
                          </td>
                          <td className="px-3 py-2">
                            {p.is_protected ? (
                              <span
                                className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                                  p.protected_violated
                                    ? "border-rose-500/50 bg-rose-500/20 text-rose-200"
                                    : "border-amber-500/40 bg-amber-500/15 text-amber-300"
                                }`}
                              >
                                <Lock className="h-2.5 w-2.5" />
                                {p.protected_violated ? "VIOLATED" : "PROTECTED"}
                              </span>
                            ) : (
                              <span className="text-[11px] text-slate-500">
                                Controllable
                              </span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* TAB 2: Independent Geometric Validation & Interference */}
            {activeTab === "validation" && (
              <div className="space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <div className="flex items-center gap-3">
                    {activeCandidate?.interference_count ? (
                      <span className="flex items-center gap-1.5 rounded border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 font-mono text-rose-200">
                        <AlertTriangle className="h-3.5 w-3.5" />
                        {activeCandidate.interference_count} Solid Interference
                        Detected
                      </span>
                    ) : (
                      <span className="flex items-center gap-1.5 rounded border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 font-mono text-emerald-200">
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Zero Solid Interferences
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => dispatch(toggleOnlyFailedChecks())}
                    className={`rounded border px-2.5 py-1 transition ${
                      review.onlyFailedChecks
                        ? "border-rose-500/50 bg-rose-500/15 text-rose-200"
                        : "border-border-subtle bg-surface-2 text-slate-400"
                    }`}
                  >
                    Failed Checks Only
                  </button>
                </div>

                <div className="space-y-2">
                  {displayedChecks.map((chk) => (
                    <div
                      key={chk.id}
                      className={`rounded-lg border p-3 text-xs ${
                        chk.passed
                          ? "border-border-subtle bg-surface-2/50"
                          : "border-rose-500/50 bg-rose-500/10"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          {chk.passed ? (
                            <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                          ) : (
                            <XCircle className="h-4 w-4 text-rose-400" />
                          )}
                          <span className="font-mono font-medium text-slate-100">
                            {chk.check_name}
                          </span>
                          <span className="rounded bg-surface-3 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                            {chk.category}
                          </span>
                        </div>
                        <div className="font-mono text-[11px] tabular-nums">
                          <span className="text-slate-400">Expected: </span>
                          <span className="text-slate-200">{chk.expected_val}</span>
                          <span className="mx-2 text-slate-600">|</span>
                          <span className="text-slate-400">Actual: </span>
                          <span
                            className={
                              chk.passed ? "text-emerald-300" : "text-rose-300"
                            }
                          >
                            {chk.actual_val}
                          </span>
                        </div>
                      </div>
                      <p className="mt-1.5 text-[11px] text-slate-400">
                        {chk.detail}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* TAB 3: Component Impact Tree (fn_component_impact_tree) */}
            {activeTab === "impact" && (
              <ImpactGraphPanel
                assemblyId={assembly.id}
                components={components}
                dependencies={dependencies}
              />
            )}

            {/* TAB 4: AgentGate Audit & Hash Chain */}
            {activeTab === "audit" && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border-subtle bg-surface-2 px-3 py-2 text-xs">
                  <div className="flex items-center gap-2">
                    <ShieldCheck
                      className={`h-4 w-4 ${
                        chainValid.valid ? "text-emerald-400" : "text-rose-400"
                      }`}
                    />
                    <span className="font-medium text-slate-100">
                      SHA-256 Append-Only Hash Chain:{" "}
                      <span
                        className={
                          chainValid.valid ? "text-emerald-300" : "text-rose-300"
                        }
                      >
                        {chainValid.valid
                          ? `VERIFIED (${chainValid.checkedCount} contiguous entries)`
                          : `BROKEN (${chainValid.reason})`}
                      </span>
                    </span>
                  </div>

                  <div className="flex items-center gap-1">
                    {(["all", "allow", "block", "escalate"] as const).map((v) => (
                      <button
                        key={v}
                        type="button"
                        onClick={() => dispatch(setAuditVerdictFilter(v))}
                        className={`rounded border px-2 py-0.5 font-mono text-[10px] uppercase ${
                          review.auditVerdictFilter === v
                            ? "border-cyan-500/50 bg-cyan-500/20 text-cyan-200"
                            : "border-border-subtle text-slate-400"
                        }`}
                      >
                        {v}
                      </button>
                    ))}
                  </div>
                </div>

                {/* v_authorization_audit_summary table */}
                <div className="overflow-x-auto rounded-lg border border-border-subtle">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-surface-2 text-[10px] uppercase tracking-wider text-slate-400">
                      <tr>
                        <th className="px-3 py-1.5">Actor</th>
                        <th className="px-3 py-1.5">Policy (v_authorization_audit_summary)</th>
                        <th className="px-3 py-1.5 text-right">Allow</th>
                        <th className="px-3 py-1.5 text-right">Block</th>
                        <th className="px-3 py-1.5 text-right">Escalate</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border-subtle font-mono text-[11px] tabular-nums">
                      {auditSummary.map((row, idx) => (
                        <tr key={`${row.actor}-${row.policy_name}-${idx}`}>
                          <td className="px-3 py-1.5 text-slate-200">{row.actor}</td>
                          <td className="px-3 py-1.5 text-cyan-300">{row.policy_name}</td>
                          <td className="px-3 py-1.5 text-right text-emerald-300">
                            {row.allow_count}
                          </td>
                          <td className="px-3 py-1.5 text-right text-rose-300">
                            {row.block_count}
                          </td>
                          <td className="px-3 py-1.5 text-right text-amber-300">
                            {row.escalate_count}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* Event Ledger */}
                <div className="space-y-2 max-h-72 overflow-y-auto">
                  {auditEvents.map((ev) => (
                    <div
                      key={ev.id}
                      className="rounded border border-border-subtle bg-surface-2/60 px-3 py-2 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                        <div className="flex items-center gap-2">
                          <span className="text-slate-500">#{ev.seq}</span>
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] uppercase ${
                              ev.verdict === "allow"
                                ? "bg-emerald-500/20 text-emerald-300"
                                : ev.verdict === "block"
                                ? "bg-rose-500/20 text-rose-300"
                                : "bg-amber-500/20 text-amber-300"
                            }`}
                          >
                            {ev.verdict}
                          </span>
                          <span className="text-slate-100">{ev.tool_name}</span>
                          <span className="text-cyan-300">{ev.policy_name}</span>
                        </div>
                        <span className="text-slate-500">{ev.actor}</span>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-300">
                        {ev.reasoning}
                      </p>
                      <div className="mt-1 font-mono text-[10px] text-slate-500">
                        {ev.prev_hash.slice(0, 10)}… → {ev.entry_hash.slice(0, 14)}…
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* TAB 5: Live SSE Execution & Parallel Swarm Lanes */}
            {activeTab === "execution" && (
              <div className="space-y-4">
                <div className="flex items-center justify-between rounded-lg border border-border-subtle bg-surface-2 px-3 py-2 text-xs">
                  <span>
                    Exchange SSE Stream:{" "}
                    <strong className="font-mono text-cyan-300">
                      {execution.connectionStatus.toUpperCase()}
                    </strong>
                  </span>
                  <span className="font-mono text-[11px] text-slate-400">
                    Last-Event-ID: {execution.lastEventId} · Reconnects:{" "}
                    {execution.reconnectCount}
                  </span>
                </div>

                {/* Parallel Swarm Worker Lanes */}
                <div className="space-y-2">
                  <div className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                    Parallel Subgraph Worker Lanes
                  </div>
                  {execution.workerLanes.length === 0 ? (
                    <div className="rounded border border-border-subtle p-4 text-xs text-slate-500">
                      Submit a Single Agent or Parallel Swarm Change Request to
                      stream worker lanes live.
                    </div>
                  ) : (
                    execution.workerLanes.map((lane) => (
                      <div
                        key={lane.workerId}
                        className="rounded-lg border border-border-subtle bg-surface-2/60 p-3 text-xs"
                      >
                        <div className="flex items-center justify-between font-mono">
                          <span className="text-cyan-300">
                            {lane.workerId} · [{lane.subgraph}]
                          </span>
                          <span
                            className={
                              lane.status === "completed"
                                ? "text-emerald-300"
                                : lane.status === "unavailable"
                                ? "text-amber-300"
                                : lane.status === "blocked"
                                ? "text-rose-300"
                                : "text-sky-300"
                            }
                          >
                            {lane.status === "unavailable"
                              ? "RUNNER UNAVAILABLE"
                              : `${lane.status.toUpperCase()} (${lane.progress}%)`}
                          </span>
                        </div>
                        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-surface-3">
                          <div
                            className={`h-full transition-all ${
                              lane.status === "unavailable"
                                ? "bg-amber-500"
                                : lane.status === "blocked"
                                ? "bg-rose-500"
                                : "bg-emerald-500"
                            }`}
                            style={{ width: `${lane.progress}%` }}
                          />
                        </div>
                        <div className="mt-1 text-[11px] text-slate-400">
                          {lane.currentOp}
                        </div>
                      </div>
                    ))
                  )}
                </div>

                {/* Historical Execution Runs */}
                <div className="space-y-2">
                  <div className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                    Recorded Execution Runs ({runs.length}) · Change Requests (
                    {changeRequests.length})
                  </div>
                  <div className="divide-y divide-border-subtle rounded-lg border border-border-subtle">
                    {runs.map((run) => (
                      <div
                        key={run.id}
                        className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 font-mono text-[11px]"
                      >
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-slate-100">{run.mode}</span>
                          <span className="text-cyan-300">
                            ({run.agent_count}w)
                          </span>
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${
                              run.status === "runner_unavailable"
                                ? "border-amber-500/50 bg-amber-500/15 text-amber-300"
                                : run.status === "completed" ||
                                  run.status === "succeeded"
                                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                : run.status === "validation_failed" ||
                                  run.status === "failed"
                                ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                                : "border-border-subtle bg-surface-2 text-slate-400"
                            }`}
                          >
                            {run.status.replace(/_/g, " ")}
                          </span>
                          {run.error_message && (
                            <span className="text-[10px] text-amber-200/90">
                              {run.error_message}
                            </span>
                          )}
                        </div>
                        <div className="text-slate-400 tabular-nums">
                          {run.wall_clock_ms} ms · {run.model_calls} calls ·{" "}
                          {run.token_usage.toLocaleString()} tok
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Sticky Reviewer Decision & Atomic Rollback Bar */}
      <div className="fixed bottom-0 left-0 right-0 z-30 border-t border-border-strong bg-surface-1/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 text-xs">
          {/* Checklist */}
          <div className="flex flex-wrap items-center gap-3">
            {checklistItems.map((item) => (
              <label
                key={item.key}
                className="flex cursor-pointer items-center gap-1.5 text-slate-300"
              >
                <input
                  type="checkbox"
                  checked={review.checklist[item.key]}
                  onChange={() => dispatch(toggleChecklistItem(item.key))}
                  className="accent-emerald-500"
                />
                <span>{item.label}</span>
              </label>
            ))}
          </div>

          {/* Comment & Actions */}
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              placeholder="Reviewer decision note..."
              value={review.reviewerComment}
              onChange={(e) => dispatch(setReviewerComment(e.target.value))}
              className="w-56 rounded-md border border-border-subtle bg-surface-2 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />

            <button
              type="button"
              disabled={actionBusy || !canCommitCandidate}
              onClick={() => submitDecision("approved")}
              title={
                isReviewer
                  ? `Atomic commit expecting HEAD v${assembly.current_version}`
                  : "Requires Reviewer role (403 as Engineer)"
              }
              className="rounded-md bg-emerald-600 px-3 py-1.5 font-medium text-white transition hover:bg-emerald-500 disabled:opacity-40"
            >
              Approve & Commit (v{assembly.current_version}→v
              {assembly.current_version + 1})
            </button>

            <button
              type="button"
              disabled={actionBusy || !canCommitCandidate}
              onClick={() => submitDecision("rework_requested")}
              className="rounded-md border border-amber-500/40 bg-amber-500/15 px-2.5 py-1.5 font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-40"
            >
              Request Rework
            </button>

            <button
              type="button"
              disabled={actionBusy || !canCommitCandidate}
              onClick={() => submitDecision("rejected")}
              className="rounded-md border border-rose-500/40 bg-rose-500/15 px-2.5 py-1.5 font-medium text-rose-200 hover:bg-rose-500/25 disabled:opacity-40"
            >
              Reject
            </button>

            {restoreTargetId && (
              <button
                type="button"
                disabled={actionBusy}
                onClick={handleRestore}
                className="flex items-center gap-1 rounded-md border border-border-strong bg-surface-2 px-2.5 py-1.5 text-slate-200 hover:bg-surface-3 disabled:opacity-40"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Restore Prior
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Change Request Modal */}
      {showCrModal && (
        <ChangeRequestModal
          assemblyId={assembly.id}
          assemblyName={assembly.name}
          defaultBackend={assembly.backend}
          components={components}
          parameters={paramDiffs}
          onClose={() => setShowCrModal(false)}
          onSubmitted={(result) => {
            if (result.status === "runner_unavailable") {
              setFeedback({
                type: "warning",
                text: `Runner Unavailable: ${
                  result.error ??
                  "Live CAD runner is offline; change request saved as open."
                }`,
              });
              setActiveTab("execution");
              loadAssembly(null);
            } else {
              setFeedback({
                type: "success",
                text: "Change request executed via live CAD runner and candidate revision staged.",
              });
              loadAssembly(result.revisionId ?? null);
            }
          }}
        />
      )}
    </div>
  );
}
