"use client";

import { useEffect, useState } from "react";
import { GitBranch, ArrowRight, RefreshCw } from "lucide-react";
import type {
  ComponentItem,
  DependencyEdgeItem,
  ImpactNodeItem,
} from "@/lib/types";
import { useAppDispatch, useAppSelector } from "@/store/hooks";
import { setHighlightedComponent } from "@/store/reviewSlice";

interface ImpactGraphPanelProps {
  assemblyId: string;
  components: ComponentItem[];
  dependencies: DependencyEdgeItem[];
}

const DEPTH_BADGE: Record<number, string> = {
  0: "bg-cyan-500/20 text-cyan-300 border-cyan-500/40",
  1: "bg-amber-500/20 text-amber-300 border-amber-500/40",
  2: "bg-orange-500/20 text-orange-300 border-orange-500/40",
  3: "bg-rose-500/20 text-rose-300 border-rose-500/40",
};

export default function ImpactGraphPanel({
  assemblyId,
  components,
  dependencies,
}: ImpactGraphPanelProps) {
  const dispatch = useAppDispatch();
  const highlighted = useAppSelector((s) => s.review.highlightedComponentKey);
  const selectedKey = highlighted ?? components[0]?.component_key ?? "";

  const [impactNodes, setImpactNodes] = useState<ImpactNodeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [queryMs, setQueryMs] = useState<number | null>(null);

  useEffect(() => {
    if (!assemblyId || !selectedKey) return;
    let active = true;
    setLoading(true);
    fetch(
      `/api/assemblies/${assemblyId}/impact?componentKey=${encodeURIComponent(
        selectedKey
      )}`
    )
      .then((r) => r.json())
      .then((data) => {
        if (!active) return;
        setImpactNodes(data.impacted ?? []);
        setQueryMs(typeof data.query_ms === "number" ? data.query_ms : null);
        setLoading(false);
      })
      .catch(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [assemblyId, selectedKey]);

  const depthByKey = new Map<string, number>();
  for (const n of impactNodes) {
    depthByKey.set(n.component_key, n.depth);
  }

  // Deterministic circular layout for SVG component graph
  const width = 560;
  const height = 230;
  const cx = width / 2;
  const cy = height / 2;
  const rx = 205;
  const ry = 82;

  const coords = new Map<string, { x: number; y: number }>();
  components.forEach((c, i) => {
    const angle = (i / Math.max(components.length, 1)) * Math.PI * 2 - Math.PI / 2;
    coords.set(c.component_key, {
      x: cx + Math.cos(angle) * rx,
      y: cy + Math.sin(angle) * ry,
    });
  });

  return (
    <div className="space-y-4">
      {/* Component Origin Selector */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs font-medium text-slate-400 mr-1 flex items-center gap-1">
            <GitBranch className="h-3.5 w-3.5 text-cyan-400" />
            Origin Component:
          </span>
          {components.map((c) => {
            const active = c.component_key === selectedKey;
            return (
              <button
                key={c.id}
                type="button"
                onClick={() => dispatch(setHighlightedComponent(c.component_key))}
                className={`rounded border px-2 py-1 font-mono text-[11px] transition ${
                  active
                    ? "border-cyan-500/50 bg-cyan-500/20 text-cyan-200"
                    : "border-border-subtle bg-surface-2 text-slate-300 hover:border-border-strong"
                }`}
              >
                {c.component_key}
              </button>
            );
          })}
        </div>
        <div className="flex items-center gap-2 font-mono text-[11px] text-slate-400">
          {loading && <RefreshCw className="h-3 w-3 animate-spin text-cyan-400" />}
          <span>
            fn_component_impact_tree()
            {queryMs !== null ? ` · ${queryMs} ms` : ""}
          </span>
        </div>
      </div>

      {/* Interactive SVG Dependency Graph */}
      <div className="rounded-lg border border-border-subtle bg-[#0b1017] p-3">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="h-[220px] w-full select-none"
        >
          {dependencies.map((edge) => {
            const p1 = coords.get(edge.source_key);
            const p2 = coords.get(edge.target_key);
            if (!p1 || !p2) return null;
            const impactedEdge =
              depthByKey.has(edge.source_key) && depthByKey.has(edge.target_key);
            const mx = (p1.x + p2.x) / 2;
            const my = (p1.y + p2.y) / 2;
            return (
              <g key={edge.id}>
                <line
                  x1={p1.x}
                  y1={p1.y}
                  x2={p2.x}
                  y2={p2.y}
                  stroke={impactedEdge ? "#f59e0b" : "#334155"}
                  strokeWidth={impactedEdge ? 2 : 1.2}
                  strokeDasharray={
                    edge.constraint_kind === "non_interference" ? "4 3" : undefined
                  }
                  opacity={impactedEdge ? 0.85 : 0.45}
                />
                <rect
                  x={mx - 44}
                  y={my - 8}
                  width={88}
                  height={16}
                  rx={3}
                  fill="#0f141b"
                  stroke="#222d3d"
                />
                <text
                  x={mx}
                  y={my + 3}
                  textAnchor="middle"
                  fill="#94a3b8"
                  fontSize="8.5"
                  fontFamily="monospace"
                >
                  {edge.constraint_kind.replace(/_/g, " ")}
                </text>
              </g>
            );
          })}

          {components.map((c) => {
            const pos = coords.get(c.component_key);
            if (!pos) return null;
            const depth = depthByKey.get(c.component_key);
            const isOrigin = depth === 0;
            const fill =
              depth === 0
                ? "#0e7490"
                : depth === 1
                ? "#92400e"
                : depth === 2
                ? "#9a3412"
                : depth !== undefined
                ? "#881337"
                : "#1e293b";
            const stroke =
              depth === 0
                ? "#22d3ee"
                : depth === 1
                ? "#fbbf24"
                : depth !== undefined
                ? "#fb7185"
                : "#475569";

            return (
              <g
                key={c.id}
                onClick={() =>
                  dispatch(setHighlightedComponent(c.component_key))
                }
                className="cursor-pointer"
              >
                <rect
                  x={pos.x - 62}
                  y={pos.y - 18}
                  width={124}
                  height={36}
                  rx={6}
                  fill={fill}
                  stroke={stroke}
                  strokeWidth={isOrigin ? 2 : 1.2}
                />
                <text
                  x={pos.x}
                  y={pos.y - 2}
                  textAnchor="middle"
                  fill="#f8fafc"
                  fontSize="10"
                  fontFamily="monospace"
                  fontWeight={isOrigin ? 700 : 500}
                >
                  {c.component_key}
                </text>
                <text
                  x={pos.x}
                  y={pos.y + 11}
                  textAnchor="middle"
                  fill="#cbd5e1"
                  fontSize="8.5"
                >
                  {depth !== undefined ? `depth ${depth} · ` : ""}
                  {c.owner_group}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Recursive CTE Impact Propagation Table */}
      <div className="overflow-x-auto rounded-lg border border-border-subtle">
        <table className="w-full text-left text-xs">
          <thead className="bg-surface-2 text-[11px] uppercase tracking-wider text-slate-400">
            <tr>
              <th className="px-3 py-2">Depth</th>
              <th className="px-3 py-2">Component</th>
              <th className="px-3 py-2">Owner / Material</th>
              <th className="px-3 py-2">Coupling Constraint</th>
              <th className="px-3 py-2">Propagation Path (Recursive CTE)</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border-subtle bg-surface-1">
            {impactNodes.map((n) => (
              <tr key={n.component_id} className="hover:bg-surface-2/70">
                <td className="px-3 py-2">
                  <span
                    className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                      DEPTH_BADGE[Math.min(n.depth, 3)]
                    }`}
                  >
                    D{n.depth}
                  </span>
                </td>
                <td className="px-3 py-2">
                  <div className="font-mono font-medium text-slate-100">
                    {n.component_key}
                  </div>
                  <div className="text-[11px] text-slate-400">
                    {n.component_name}
                  </div>
                </td>
                <td className="px-3 py-2 text-slate-300">
                  <div>{n.owner_group}</div>
                  <div className="text-[11px] text-slate-500">{n.material}</div>
                </td>
                <td className="px-3 py-2 font-mono text-[11px]">
                  <span className="text-amber-300">{n.constraint_kind}</span>
                  {n.depth > 0 && (
                    <div className="text-[10px] text-slate-400">
                      clr ≥ {n.min_clearance_mm}mm · tol ±{n.tolerance_mm}mm
                    </div>
                  )}
                </td>
                <td className="px-3 py-2 font-mono text-[11px] text-slate-300">
                  <div className="flex flex-wrap items-center gap-1">
                    {n.impact_path.map((step, idx) => (
                      <span key={`${step}-${idx}`} className="flex items-center gap-1">
                        <span
                          className={
                            idx === 0
                              ? "text-cyan-300"
                              : idx === n.impact_path.length - 1
                              ? "text-emerald-300 font-medium"
                              : "text-slate-400"
                          }
                        >
                          {step}
                        </span>
                        {idx < n.impact_path.length - 1 && (
                          <ArrowRight className="h-3 w-3 text-slate-600" />
                        )}
                      </span>
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
