"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Layers,
  RefreshCw,
  Search,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import type { AssemblySummaryItem, ReviewQueueItem } from "@/lib/types";
import { useAppDispatch, useAppSelector } from "@/store/hooks";
import { setQueueSearch, setQueueStatusFilter } from "@/store/reviewSlice";

const STATUS_STYLES: Record<string, string> = {
  staged: "border-cyan-500/40 bg-cyan-500/15 text-cyan-300",
  pending_review: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  rework_requested: "border-orange-500/40 bg-orange-500/15 text-orange-300",
  committed: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  rejected: "border-rose-500/40 bg-rose-500/15 text-rose-300",
};

export default function ReviewQueueView() {
  const dispatch = useAppDispatch();
  const { queueStatusFilter, queueSearch } = useAppSelector((s) => s.review);
  const lastEventId = useAppSelector((s) => s.execution.lastEventId);

  const [queue, setQueue] = useState<ReviewQueueItem[]>([]);
  const [assemblies, setAssemblies] = useState<AssemblySummaryItem[]>([]);
  const [queryMs, setQueryMs] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [qRes, aRes] = await Promise.all([
        fetch(
          `/api/review-queue?status=${encodeURIComponent(queueStatusFilter)}&limit=100`
        ).then((r) => r.json()),
        fetch("/api/assemblies?status=active&limit=50").then((r) => r.json()),
      ]);
      setQueue(qRes.items ?? []);
      setQueryMs(typeof qRes.query_ms === "number" ? qRes.query_ms : null);
      setAssemblies(aRes.assemblies ?? []);
    } finally {
      setLoading(false);
    }
  }, [queueStatusFilter]);

  useEffect(() => {
    loadData();
  }, [loadData, lastEventId]);

  const filteredQueue = queue.filter((item) => {
    if (!queueSearch.trim()) return true;
    const q = queueSearch.toLowerCase();
    return (
      item.assembly_name.toLowerCase().includes(q) ||
      item.assembly_slug.toLowerCase().includes(q) ||
      (item.change_request_title ?? "").toLowerCase().includes(q) ||
      item.assembly_family.toLowerCase().includes(q)
    );
  });

  const cleanPassing = queue.filter(
    (q) => q.validation_passed && q.interference_count === 0
  ).length;
  const clashCount = queue.filter(
    (q) => !q.validation_passed || q.interference_count > 0
  ).length;
  const authBlocks = queue.reduce(
    (acc, q) => acc + Number(q.revision_auth_denial_count || 0),
    0
  );

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-50">
            Engineering Change Review Queue
          </h1>
          <p className="mt-1 text-xs text-slate-400">
            Powered live by PostgreSQL view{" "}
            <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-cyan-300">
              v_assembly_review_queue
            </code>{" "}
            · Isolated candidate revisions require independent geometric validation
            and reviewer sign-off before atomic commit.
          </p>
        </div>

        <button
          type="button"
          onClick={loadData}
          className="flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-2 px-3 py-1.5 text-xs text-slate-200 hover:border-border-strong hover:bg-surface-3"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
          {queryMs !== null && (
            <span className="ml-1 font-mono text-[10px] text-emerald-400">
              {queryMs}ms
            </span>
          )}
        </button>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Active Review Queue</span>
            <Clock className="h-4 w-4 text-cyan-400" />
          </div>
          <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-slate-50">
            {queue.length}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            Staged, pending & rework candidates
          </div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Ready to Commit</span>
            <CheckCircle2 className="h-4 w-4 text-emerald-400" />
          </div>
          <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-emerald-300">
            {cleanPassing}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            All B-Rep & clearance checks green
          </div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Geometric Failures / Clashes</span>
            <AlertTriangle className="h-4 w-4 text-rose-400" />
          </div>
          <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-rose-300">
            {clashCount}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            Requires rework or rejection
          </div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>AgentGate Blocks Logged</span>
            <ShieldAlert className="h-4 w-4 text-amber-400" />
          </div>
          <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-amber-300">
            {authBlocks}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            Fail-closed protected param enforcement
          </div>
        </div>
      </div>

      {/* Filter Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border-subtle bg-surface-1 p-3">
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          {(
            [
              { id: "all", label: "All Queued" },
              { id: "staged", label: "Staged" },
              { id: "pending_review", label: "Pending Review" },
              { id: "rework_requested", label: "Rework Requested" },
            ] as const
          ).map((f) => (
            <button
              key={f.id}
              type="button"
              onClick={() => dispatch(setQueueStatusFilter(f.id))}
              className={`rounded-md border px-2.5 py-1 transition ${
                queueStatusFilter === f.id
                  ? "border-cyan-500/50 bg-cyan-500/15 text-cyan-200"
                  : "border-transparent text-slate-400 hover:bg-surface-2 hover:text-slate-200"
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>

        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
          <input
            type="text"
            placeholder="Filter assemblies, ECNs, families..."
            value={queueSearch}
            onChange={(e) => dispatch(setQueueSearch(e.target.value))}
            className="w-full rounded-md border border-border-subtle bg-surface-2 py-1.5 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
          />
        </div>
      </div>

      {/* Queue Table */}
      <div className="overflow-x-auto rounded-lg border border-border-subtle bg-surface-1">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-border-subtle bg-surface-2 text-[11px] uppercase tracking-wider text-slate-400">
            <tr>
              <th className="px-4 py-3">Assembly & ECN</th>
              <th className="px-4 py-3">Kernel / Rev</th>
              <th className="px-4 py-3">Status</th>
              <th className="px-4 py-3">Geometric Validation</th>
              <th className="px-4 py-3">AgentGate Guard</th>
              <th className="px-4 py-3 text-right">Inspect</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border-subtle">
            {filteredQueue.length === 0 ? (
              <tr>
                <td
                  colSpan={6}
                  className="px-4 py-10 text-center text-slate-500"
                >
                  {loading
                    ? "Loading review queue from PostgreSQL..."
                    : "No pending revisions match the current filter."}
                </td>
              </tr>
            ) : (
              filteredQueue.map((item) => (
                <tr
                  key={item.revision_id}
                  className="transition hover:bg-surface-2/70"
                >
                  <td className="px-4 py-3.5">
                    <div className="font-medium text-slate-100">
                      {item.assembly_name}
                    </div>
                    <div className="mt-0.5 text-[11px] text-cyan-300">
                      {item.change_request_title ?? "Manual Staged Candidate"}
                    </div>
                    <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                      {item.assembly_slug} · family: {item.assembly_family} · by{" "}
                      {item.created_by}
                    </div>
                  </td>

                  <td className="px-4 py-3.5 font-mono">
                    <span
                      className={`inline-flex rounded border px-1.5 py-0.5 text-[10px] uppercase ${
                        item.revision_backend === "solidworks"
                          ? "border-indigo-500/40 bg-indigo-500/15 text-indigo-300"
                          : "border-slate-600 bg-surface-3 text-slate-300"
                      }`}
                    >
                      {item.revision_backend}
                    </span>
                    <div className="mt-1 text-[11px] text-slate-300 tabular-nums">
                      head v{item.assembly_current_version} → cand v
                      {item.revision_version}
                    </div>
                  </td>

                  <td className="px-4 py-3.5">
                    <span
                      className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase ${
                        STATUS_STYLES[item.revision_status] ??
                        "border-border-subtle bg-surface-2 text-slate-300"
                      }`}
                    >
                      {item.revision_status.replace(/_/g, " ")}
                    </span>
                  </td>

                  <td className="px-4 py-3.5">
                    <div className="flex items-center gap-1.5">
                      {item.validation_passed && item.interference_count === 0 ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                      ) : (
                        <XCircle className="h-4 w-4 text-rose-400" />
                      )}
                      <span
                        className={`font-mono font-medium tabular-nums ${
                          item.validation_passed
                            ? "text-emerald-300"
                            : "text-rose-300"
                        }`}
                      >
                        {item.total_validation_count -
                          item.failed_validation_count}
                        /{item.total_validation_count} checks
                      </span>
                    </div>
                    <div className="mt-0.5 font-mono text-[10px] text-slate-400 tabular-nums">
                      {item.interference_count} clashes ·{" "}
                      {Number(item.mass_kg).toFixed(2)} kg
                    </div>
                  </td>

                  <td className="px-4 py-3.5">
                    {item.latest_auth_denial_policy ? (
                      <div>
                        <span className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                          <ShieldAlert className="h-3 w-3" />
                          {item.revision_auth_denial_count} rev blocked
                        </span>
                        <div className="mt-0.5 max-w-[200px] truncate font-mono text-[10px] text-slate-400">
                          {item.latest_auth_denial_policy}
                        </div>
                      </div>
                    ) : (
                      <span className="font-mono text-[11px] text-emerald-400/80">
                        0 rev denials
                      </span>
                    )}
                    {typeof item.assembly_block_count === "number" &&
                      item.assembly_block_count > 0 && (
                        <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                          {item.assembly_block_count} assembly-level total
                        </div>
                      )}
                  </td>

                  <td className="px-4 py-3.5 text-right">
                    <Link
                      href={`/assemblies/${item.assembly_id}?candidate=${item.revision_id}`}
                      className="inline-flex items-center gap-1 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 font-medium text-cyan-200 transition hover:bg-cyan-500/25"
                    >
                      Review Diff
                      <ArrowRight className="h-3.5 w-3.5" />
                    </Link>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Assembly Catalog */}
      <div className="space-y-3">
        <div className="flex items-center gap-2 text-sm font-medium text-slate-200">
          <Layers className="h-4 w-4 text-cyan-400" />
          <span>Tracked CAD Assemblies ({assemblies.length})</span>
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {assemblies.map((asm) => (
            <Link
              key={asm.id}
              href={`/assemblies/${asm.id}`}
              className="group rounded-lg border border-border-subtle bg-surface-1 p-4 transition hover:border-cyan-500/50 hover:bg-surface-2"
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-sm font-medium text-slate-100 group-hover:text-cyan-300 transition">
                    {asm.name}
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                    {asm.slug}
                  </div>
                </div>
                <span className="rounded border border-border-strong bg-surface-3 px-2 py-0.5 font-mono text-[11px] text-slate-200">
                  v{asm.current_version}
                </span>
              </div>
              <div className="mt-3 flex items-center justify-between text-[11px] text-slate-400">
                <span className="font-mono uppercase">{asm.backend}</span>
                <span>{asm.family}</span>
              </div>
            </Link>
          ))}
        </div>
      </div>
    </div>
  );
}
