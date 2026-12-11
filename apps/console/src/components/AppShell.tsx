"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  Cpu,
  KeyRound,
  Radio,
  ShieldCheck,
  UserCheck,
  Wrench,
} from "lucide-react";
import { useAppDispatch, useAppSelector } from "@/store/hooks";
import { setSession } from "@/store/reviewSlice";
import {
  pushStreamEvent,
  recordReconnectAttempt,
  setConnectionStatus,
  LiveStreamEvent,
} from "@/store/executionSlice";
import type { UserRole } from "@/lib/auth";

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const dispatch = useAppDispatch();
  const { sessionUser, sessionRole } = useAppSelector((s) => s.review);
  const { connectionStatus, reconnectCount, lastEventId, events } =
    useAppSelector((s) => s.execution);

  const [switchingRole, setSwitchingRole] = useState(false);
  const [showFeed, setShowFeed] = useState(false);
  const [showElevateModal, setShowElevateModal] = useState(false);
  const [elevationKey, setElevationKey] = useState("");
  const [elevationError, setElevationError] = useState<string | null>(null);
  const lastEventIdRef = useRef(0);
  lastEventIdRef.current = lastEventId;

  // Initialize authenticated HMAC session on mount
  useEffect(() => {
    fetch("/api/auth/session")
      .then((r) => r.json())
      .then((data) => {
        if (data.user && data.role) {
          dispatch(
            setSession({
              user: data.user,
              role: data.role,
              token: data.token ?? null,
            })
          );
        }
      })
      .catch(() => {});
  }, [dispatch]);

  // Connect to Go Exchange SSE stream with exponential backoff & Last-Event-ID replay
  useEffect(() => {
    const baseUrl =
      process.env.NEXT_PUBLIC_EXCHANGE_URL || "http://localhost:8090";
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;
    let backoff = 1500;

    function connect() {
      if (cancelled) return;
      const url = `${baseUrl}/api/v1/events/stream?lastEventId=${lastEventIdRef.current}`;
      es = new EventSource(url);

      es.onopen = () => {
        backoff = 1500;
        dispatch(setConnectionStatus("connected"));
      };

      const handleEvent = (raw: MessageEvent) => {
        try {
          const parsed = JSON.parse(raw.data) as LiveStreamEvent;
          if (parsed && typeof parsed.id === "number") {
            dispatch(pushStreamEvent(parsed));
          }
        } catch {
          // Ignore malformed keepalive frames
        }
      };

      const eventTypes = [
        "revision.staged",
        "revision.committed",
        "revision.restored",
        "revision.rejected",
        "revision.rework_requested",
        "change_request.created",
        "execution.started",
        "execution.worker_update",
        "execution.runner_unavailable",
      ];
      eventTypes.forEach((t) => es?.addEventListener(t, handleEvent));
      es.onmessage = handleEvent;

      es.onerror = () => {
        es?.close();
        es = null;
        if (cancelled) return;
        dispatch(recordReconnectAttempt({ backoffMs: backoff }));
        timer = setTimeout(() => {
          backoff = Math.min(backoff * 2, 15_000);
          connect();
        }, backoff);
      };
    }

    connect();

    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
      es?.close();
    };
  }, [dispatch]);

  async function switchRole(role: UserRole, key?: string) {
    if (role === sessionRole || switchingRole) return;
    if (role === "reviewer" && !key) {
      setElevationError(null);
      setShowElevateModal(true);
      return;
    }
    setSwitchingRole(true);
    setElevationError(null);
    try {
      const resp = await fetch("/api/auth/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          role === "reviewer" ? { role, elevation_key: key } : { role }
        ),
      });
      const data = await resp.json();
      if (resp.ok && data.role) {
        dispatch(
          setSession({
            user: data.user,
            role: data.role,
            token: data.token ?? null,
          })
        );
        setShowElevateModal(false);
        setElevationKey("");
        setElevationError(null);
      } else {
        setElevationError(data.error ?? "Reviewer role elevation failed");
      }
    } catch {
      setElevationError("Network error while elevating role");
    } finally {
      setSwitchingRole(false);
    }
  }

  async function handleElevateSubmit(e: React.FormEvent) {
    e.preventDefault();
    await switchRole("reviewer", elevationKey.trim());
  }

  return (
    <div className="min-h-screen bg-surface-0 text-slate-100 flex flex-col">
      <header className="sticky top-0 z-40 border-b border-border-subtle bg-surface-1/95 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-[1600px] items-center justify-between px-4 sm:px-6">
          {/* Left: Brand & Nav */}
          <div className="flex items-center gap-6">
            <Link href="/" className="flex items-center gap-2.5 group">
              <div className="flex h-8 w-8 items-center justify-center rounded-md border border-cyan-500/40 bg-cyan-500/15 text-cyan-300">
                <Cpu className="h-4 w-4" />
              </div>
              <div className="leading-tight">
                <div className="font-mono text-sm font-bold tracking-wider text-slate-100">
                  DATUM
                </div>
                <div className="text-[10px] uppercase tracking-widest text-slate-400">
                  CAD Change Console
                </div>
              </div>
            </Link>

            <nav className="hidden sm:flex items-center gap-1 text-xs">
              <Link
                href="/"
                className={`rounded-md px-3 py-1.5 font-medium transition ${
                  pathname === "/"
                    ? "bg-surface-3 text-white border border-border-strong"
                    : "text-slate-400 hover:text-slate-100 hover:bg-surface-2 border border-transparent"
                }`}
              >
                Review Queue
              </Link>
              {pathname.startsWith("/assemblies/") && (
                <span className="rounded-md border border-cyan-500/30 bg-cyan-500/10 px-3 py-1.5 font-mono text-[11px] text-cyan-300">
                  Assembly Diff Console
                </span>
              )}
            </nav>
          </div>

          {/* Right: Live SSE Status + Role Switcher */}
          <div className="flex items-center gap-3">
            {/* SSE Status Pill */}
            <div className="relative">
              <button
                type="button"
                onClick={() => setShowFeed((v) => !v)}
                className={`flex items-center gap-2 rounded-md border px-2.5 py-1.5 font-mono text-[11px] transition ${
                  connectionStatus === "connected"
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                    : connectionStatus === "reconnecting"
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-300"
                    : "border-border-subtle bg-surface-2 text-slate-400"
                }`}
              >
                <Radio
                  className={`h-3 w-3 ${
                    connectionStatus === "connected" ? "animate-pulse" : ""
                  }`}
                />
                <span>
                  SSE:{" "}
                  {connectionStatus === "connected"
                    ? "LIVE"
                    : connectionStatus === "reconnecting"
                    ? `RETRY #${reconnectCount}`
                    : "OFFLINE"}
                </span>
                <span className="text-slate-500">|</span>
                <span className="tabular-nums">#{lastEventId}</span>
              </button>

              {showFeed && (
                <div className="absolute right-0 mt-2 w-96 rounded-lg border border-border-strong bg-surface-1 shadow-2xl">
                  <div className="flex items-center justify-between border-b border-border-subtle px-3 py-2 text-xs">
                    <span className="flex items-center gap-1.5 font-medium text-slate-200">
                      <Activity className="h-3.5 w-3.5 text-cyan-400" />
                      Exchange Outbox Stream
                    </span>
                    <span className="font-mono text-[10px] text-slate-400">
                      {events.length} events
                    </span>
                  </div>
                  <div className="max-h-72 divide-y divide-border-subtle overflow-y-auto">
                    {events.length === 0 ? (
                      <div className="p-4 text-center text-xs text-slate-500">
                        Waiting for outbox events from Go Exchange (:8090)...
                      </div>
                    ) : (
                      events.slice(0, 15).map((ev) => (
                        <div key={ev.id} className="px-3 py-2 text-[11px]">
                          <div className="flex items-center justify-between">
                            <span className="font-mono font-medium text-cyan-300">
                              {ev.event_type}
                            </span>
                            <span className="font-mono text-[10px] text-slate-500">
                              id:{ev.id}
                            </span>
                          </div>
                          <div className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                            {JSON.stringify(ev.payload_json)}
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Role-Authenticated Session Switcher (Explicit Reviewer Elevation) */}
            <div className="relative">
              <div className="flex items-center rounded-md border border-border-subtle bg-surface-2 p-0.5 text-xs">
                <button
                  type="button"
                  disabled={switchingRole}
                  onClick={() => switchRole("engineer")}
                  className={`flex items-center gap-1 rounded px-2.5 py-1 transition ${
                    sessionRole === "engineer"
                      ? "bg-sky-500/20 text-sky-200 border border-sky-500/40"
                      : "text-slate-400 hover:text-slate-200 border border-transparent"
                  }`}
                >
                  <Wrench className="h-3 w-3" />
                  <span>Engineer</span>
                </button>
                <button
                  type="button"
                  disabled={switchingRole}
                  onClick={() => switchRole("reviewer")}
                  className={`flex items-center gap-1 rounded px-2.5 py-1 transition ${
                    sessionRole === "reviewer"
                      ? "bg-emerald-500/20 text-emerald-200 border border-emerald-500/40"
                      : "text-slate-400 hover:text-slate-200 border border-transparent"
                  }`}
                >
                  <UserCheck className="h-3 w-3" />
                  <span>{sessionRole === "reviewer" ? "Reviewer" : "Elevate Reviewer"}</span>
                </button>
              </div>

              {showElevateModal && (
                <div className="absolute right-0 mt-2 w-80 rounded-lg border border-border-strong bg-surface-1 p-3.5 shadow-2xl">
                  <div className="flex items-center gap-1.5 text-xs font-medium text-slate-100">
                    <KeyRound className="h-3.5 w-3.5 text-emerald-400" />
                    Explicit Reviewer Role Elevation
                  </div>
                  <p className="mt-1 text-[11px] text-slate-400">
                    Default sessions operate with least-privilege{" "}
                    <code className="font-mono text-sky-300">engineer</code> role
                    (403 on commit/restore). Enter{" "}
                    <code className="font-mono text-emerald-300">DATUM_REVIEWER_KEY</code>{" "}
                    to elevate.
                  </p>
                  <form onSubmit={handleElevateSubmit} className="mt-2.5 space-y-2">
                    <input
                      type="password"
                      required
                      autoFocus
                      placeholder="Enter reviewer elevation key..."
                      value={elevationKey}
                      onChange={(e) => setElevationKey(e.target.value)}
                      className="w-full rounded border border-border-subtle bg-surface-2 px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                    />
                    {elevationError && (
                      <div className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-1 text-[11px] text-rose-200">
                        {elevationError}
                      </div>
                    )}
                    <div className="flex items-center justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          setShowElevateModal(false);
                          setElevationError(null);
                        }}
                        className="rounded border border-border-subtle px-2 py-1 text-[11px] text-slate-300 hover:bg-surface-2"
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        disabled={switchingRole || !elevationKey.trim()}
                        className="rounded bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                      >
                        {switchingRole ? "Verifying..." : "Elevate to Reviewer"}
                      </button>
                    </div>
                  </form>
                </div>
              )}
            </div>

            <div className="hidden lg:flex items-center gap-1.5 rounded border border-border-subtle bg-surface-2 px-2.5 py-1 text-[11px] text-slate-300">
              <ShieldCheck
                className={`h-3.5 w-3.5 ${
                  sessionRole === "reviewer" ? "text-emerald-400" : "text-sky-400"
                }`}
              />
              <span className="font-mono">{sessionUser}</span>
              <span className="font-mono text-[10px] uppercase text-slate-500">
                ({sessionRole})
              </span>
            </div>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[1600px] flex-1 px-4 py-6 sm:px-6">
        {children}
      </main>
    </div>
  );
}
