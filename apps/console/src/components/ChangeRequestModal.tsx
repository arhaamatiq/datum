"use client";

import { useState } from "react";
import { X, ShieldAlert, Cpu, Users, Play } from "lucide-react";
import type { ComponentItem, ParameterDiffRow } from "@/lib/types";

export interface ChangeRequestSubmissionResult {
  revisionId?: string;
  status?: string;
  error?: string;
}

interface ChangeRequestModalProps {
  assemblyId: string;
  assemblyName: string;
  defaultBackend: string;
  components: ComponentItem[];
  parameters: ParameterDiffRow[];
  onClose: () => void;
  onSubmitted: (result: ChangeRequestSubmissionResult) => void;
}

export default function ChangeRequestModal({
  assemblyId,
  assemblyName,
  defaultBackend,
  components,
  parameters,
  onClose,
  onSubmitted,
}: ChangeRequestModalProps) {
  const [title, setTitle] = useState(`ECN: Parametric Update on ${assemblyName}`);
  const [prompt, setPrompt] = useState(
    "Apply bounded parametric clearance & structural stiffness adjustments within authorized scope while keeping protected datum features immutable."
  );
  const [backend, setBackend] = useState<"opencascade" | "solidworks">(
    defaultBackend === "solidworks" ? "solidworks" : "opencascade"
  );
  const [mode, setMode] = useState<"single_agent" | "parallel_swarm">(
    "single_agent"
  );
  const [agentCount, setAgentCount] = useState(4);

  const [selectedComponents, setSelectedComponents] = useState<string[]>(
    components.slice(0, 2).map((c) => c.component_key)
  );
  const [selectedParams, setSelectedParams] = useState<string[]>(
    parameters
      .filter((p) => !p.is_protected)
      .slice(0, 2)
      .map((p) => p.qualified_name)
  );
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function toggleItem(list: string[], item: string, setter: (v: string[]) => void) {
    if (list.includes(item)) setter(list.filter((x) => x !== item));
    else setter([...list, item]);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const resp = await fetch("/api/change-requests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          assembly_id: assemblyId,
          title,
          prompt,
          backend,
          mode,
          agent_count: mode === "parallel_swarm" ? agentCount : 1,
          allowed_components: selectedComponents,
          allowed_params: selectedParams,
          auto_execute: true,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setError(data.error ?? "Failed to create change request");
        setSubmitting(false);
        return;
      }
      onSubmitted({
        revisionId: data.execution?.revision_id,
        status: data.execution?.status,
        error: data.execution?.error,
      });
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
      setSubmitting(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="w-full max-w-2xl rounded-xl border border-border-strong bg-surface-1 shadow-2xl">
        <div className="flex items-center justify-between border-b border-border-subtle px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">
              Submit Engineering Change Request (ECN)
            </h2>
            <p className="text-xs text-slate-400">{assemblyName}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-surface-3 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-5 text-xs">
          <div>
            <label className="block text-[11px] font-medium uppercase tracking-wider text-slate-400 mb-1">
              Change Request Title
            </label>
            <input
              type="text"
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full rounded-md border border-border-subtle bg-surface-2 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <div>
            <label className="block text-[11px] font-medium uppercase tracking-wider text-slate-400 mb-1">
              Engineering Specification Prompt
            </label>
            <textarea
              rows={3}
              required
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              className="w-full rounded-md border border-border-subtle bg-surface-2 px-3 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          {/* Backend & Execution Topology */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="rounded-lg border border-border-subtle bg-surface-2 p-3">
              <div className="mb-2 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
                <Cpu className="h-3.5 w-3.5 text-cyan-400" />
                CAD Geometry Kernel
              </div>
              <div className="grid grid-cols-2 gap-1.5">
                {(["opencascade", "solidworks"] as const).map((b) => (
                  <button
                    key={b}
                    type="button"
                    onClick={() => setBackend(b)}
                    className={`rounded border px-2 py-1.5 font-mono text-[11px] transition ${
                      backend === b
                        ? "border-cyan-500/60 bg-cyan-500/20 text-cyan-200"
                        : "border-border-subtle bg-surface-1 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {b === "opencascade" ? "OpenCASCADE" : "SOLIDWORKS COM"}
                  </button>
                ))}
              </div>
            </div>

            <div className="rounded-lg border border-border-subtle bg-surface-2 p-3">
              <div className="mb-2 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
                <Users className="h-3.5 w-3.5 text-emerald-400" />
                Agent Execution Mode
              </div>
              <div className="grid grid-cols-2 gap-1.5">
                <button
                  type="button"
                  onClick={() => setMode("single_agent")}
                  className={`rounded border px-2 py-1.5 font-mono text-[11px] transition ${
                    mode === "single_agent"
                      ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-200"
                      : "border-border-subtle bg-surface-1 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Single Agent
                </button>
                <button
                  type="button"
                  onClick={() => setMode("parallel_swarm")}
                  className={`rounded border px-2 py-1.5 font-mono text-[11px] transition ${
                    mode === "parallel_swarm"
                      ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-200"
                      : "border-border-subtle bg-surface-1 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Parallel Swarm
                </button>
              </div>
              {mode === "parallel_swarm" && (
                <div className="mt-2 flex items-center gap-2 text-[11px] text-slate-300">
                  <span>Workers:</span>
                  {[2, 4, 8].map((n) => (
                    <button
                      key={n}
                      type="button"
                      onClick={() => setAgentCount(n)}
                      className={`rounded border px-2 py-0.5 font-mono ${
                        agentCount === n
                          ? "border-emerald-400 bg-emerald-500/20 text-emerald-200"
                          : "border-border-subtle bg-surface-1 text-slate-400"
                      }`}
                    >
                      {n}x
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* AgentGate Scope Policy Config */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <div className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
                AgentGate Allowed Components
              </div>
              <div className="max-h-36 space-y-1 overflow-y-auto rounded-lg border border-border-subtle bg-surface-2 p-2">
                {components.map((c) => (
                  <label
                    key={c.id}
                    className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 hover:bg-surface-3"
                  >
                    <input
                      type="checkbox"
                      checked={selectedComponents.includes(c.component_key)}
                      onChange={() =>
                        toggleItem(
                          selectedComponents,
                          c.component_key,
                          setSelectedComponents
                        )
                      }
                      className="accent-cyan-500"
                    />
                    <span className="font-mono text-slate-200">
                      {c.component_key}
                    </span>
                    <span className="ml-auto text-[10px] text-slate-500">
                      {c.owner_group}
                    </span>
                  </label>
                ))}
              </div>
            </div>

            <div>
              <div className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
                AgentGate Allowed Parameters
              </div>
              <div className="max-h-36 space-y-1 overflow-y-auto rounded-lg border border-border-subtle bg-surface-2 p-2">
                {parameters.map((p) => (
                  <label
                    key={p.qualified_name}
                    className={`flex items-center gap-2 rounded px-1.5 py-1 ${
                      p.is_protected
                        ? "opacity-65 cursor-not-allowed"
                        : "cursor-pointer hover:bg-surface-3"
                    }`}
                  >
                    <input
                      type="checkbox"
                      disabled={p.is_protected}
                      checked={selectedParams.includes(p.qualified_name)}
                      onChange={() =>
                        toggleItem(
                          selectedParams,
                          p.qualified_name,
                          setSelectedParams
                        )
                      }
                      className="accent-cyan-500"
                    />
                    <span className="truncate font-mono text-[11px] text-slate-200">
                      {p.qualified_name}
                    </span>
                    {p.is_protected && (
                      <span className="ml-auto flex items-center gap-0.5 rounded bg-amber-500/20 px-1 py-0.5 font-mono text-[9px] text-amber-300">
                        <ShieldAlert className="h-2.5 w-2.5" />
                        LOCKED
                      </span>
                    )}
                  </label>
                ))}
              </div>
            </div>
          </div>

          {error && (
            <div className="rounded border border-rose-500/40 bg-rose-500/15 px-3 py-2 text-rose-200">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 border-t border-border-subtle pt-3">
            <button
              type="button"
              onClick={onClose}
              className="rounded-md border border-border-subtle px-3 py-1.5 text-slate-300 hover:bg-surface-2"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="flex items-center gap-1.5 rounded-md bg-cyan-600 px-4 py-1.5 font-medium text-white hover:bg-cyan-500 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {submitting ? "Executing Isolated Revision..." : "Submit & Execute ECN"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
