import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { eq } from "drizzle-orm";
import { db, pool } from "@/db";
import { assemblies, changeRequests } from "@/db/schema";
import { extractSession } from "@/lib/auth";

export const dynamic = "force-dynamic";

const createCrSchema = z.object({
  assembly_id: z.string().uuid(),
  title: z.string().min(3).max(200),
  prompt: z.string().min(5).max(3000),
  allowed_components: z.array(z.string()).default([]),
  allowed_params: z.array(z.string()).default([]),
  backend: z.enum(["opencascade", "solidworks"]).default("opencascade"),
  mode: z.enum(["single_agent", "parallel_swarm"]).default("single_agent"),
  agent_count: z.number().int().min(1).max(16).default(1),
  auto_execute: z.boolean().default(true),
});

function resolveCadRunnerExecuteUrl(): string {
  const raw = (
    process.env.CAD_RUNNER_URL || "http://localhost:8095/api/v1/execute"
  )
    .trim()
    .replace(/\/+$/, "");
  return raw.endsWith("/execute") ? raw : `${raw}/api/v1/execute`;
}

export async function POST(req: NextRequest) {
  const session = extractSession(req);
  const requester = session?.user ?? "m.chen@datum.eng";

  let rawBody: unknown;
  try {
    rawBody = await req.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body" }, { status: 400 });
  }

  const parsed = createCrSchema.safeParse(rawBody);
  if (!parsed.success) {
    return NextResponse.json(
      { error: "Invalid change request payload", details: parsed.error.flatten() },
      { status: 400 }
    );
  }

  const input = parsed.data;
  const asmRows = await db
    .select()
    .from(assemblies)
    .where(eq(assemblies.id, input.assembly_id))
    .limit(1);

  if (asmRows.length === 0) {
    return NextResponse.json({ error: "Assembly not found" }, { status: 404 });
  }
  const asm = asmRows[0];

  const [cr] = await db
    .insert(changeRequests)
    .values({
      assemblyId: asm.id,
      title: input.title,
      prompt: input.prompt,
      requester,
      status: "open",
      allowedComponentsJson: input.allowed_components,
      allowedParamsJson: input.allowed_params,
      baseRevisionId: asm.currentRevisionId,
      baseVersion: asm.currentVersion,
    })
    .returning();

  // Emit outbox event for CR creation
  await pool.query(
    `INSERT INTO outbox_events (event_type, aggregate_id, payload_json)
     VALUES ('change_request.created', $1::uuid, $2::jsonb)`,
    [
      asm.id,
      JSON.stringify({
        change_request_id: cr.id,
        assembly_id: asm.id,
        assembly_slug: asm.slug,
        title: cr.title,
        requester,
        mode: input.mode,
        agent_count: input.agent_count,
        backend: input.backend,
      }),
    ]
  );

  let execution: Record<string, unknown> | null = null;
  if (input.auto_execute) {
    const t0 = performance.now();
    const cadRunnerExecuteUrl = resolveCadRunnerExecuteUrl();
    const exchangeUrl = (
      process.env.EXCHANGE_URL || "http://localhost:8090"
    ).replace(/\/+$/, "");

    let recordedUnavailableRunId: string | null = null;

    // 1. Prefer live Python OpenCASCADE / AgentGate / Swarm CAD Runner
    try {
      const cadResp = await fetch(cadRunnerExecuteUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          change_request_id: cr.id,
          mode: input.mode,
          agent_count: input.agent_count,
          backend: input.backend,
        }),
        signal: AbortSignal.timeout(30_000),
      });
      if (cadResp.ok) {
        execution = (await cadResp.json()) as Record<string, unknown>;
      }
    } catch {
      // Fall through to Go Exchange proxy
    }

    // 2. Try Go Exchange execution proxy (which itself proxies to CAD_RUNNER_URL)
    if (!execution) {
      try {
        const resp = await fetch(
          `${exchangeUrl}/api/v1/change-requests/${cr.id}/execute`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              mode: input.mode,
              agent_count: input.agent_count,
              backend: input.backend,
            }),
            signal: AbortSignal.timeout(30_000),
          }
        );
        if (resp.ok) {
          execution = (await resp.json()) as Record<string, unknown>;
        } else if (resp.status === 503) {
          const body = (await resp.json().catch(() => ({}))) as {
            execution_run_id?: string;
          };
          if (body.execution_run_id) {
            recordedUnavailableRunId = body.execution_run_id;
          }
        }
      } catch {
        // Go Exchange unreachable; handled honestly below without fabricating results
      }
    }

    // 3. Neither live CAD runner nor Exchange succeeded: fail honestly with zero
    //    fabricated revisions, zero synthetic validation, and zero fake token counts.
    if (!execution) {
      const wallMs = Math.max(0, Math.round(performance.now() - t0));
      if (!recordedUnavailableRunId) {
        const runRes = await pool.query<{ id: string }>(
          `INSERT INTO execution_runs (
             change_request_id, revision_id, mode, agent_count, status,
             wall_clock_ms, model_calls, token_usage, error_message, finished_at
           )
           VALUES ($1::uuid, NULL, $2, $3, 'runner_unavailable', $4, 0, 0, 'CAD runner unavailable', NOW())
           RETURNING id`,
          [cr.id, input.mode, input.agent_count, wallMs]
        );
        recordedUnavailableRunId = runRes.rows[0]?.id ?? null;

        await pool.query(
          `INSERT INTO outbox_events (event_type, aggregate_id, payload_json)
           VALUES ('execution.runner_unavailable', $1::uuid, $2::jsonb)`,
          [
            asm.id,
            JSON.stringify({
              execution_run_id: recordedUnavailableRunId,
              change_request_id: cr.id,
              assembly_id: asm.id,
              assembly_slug: asm.slug,
              mode: input.mode,
              agent_count: input.agent_count,
              backend: input.backend,
              status: "runner_unavailable",
              error: "Live CAD runner is offline; change request saved as open.",
              wall_clock_ms: wallMs,
            }),
          ]
        );
      }

      execution = {
        status: "runner_unavailable",
        error: "Live CAD runner is offline; change request saved as open.",
        ...(recordedUnavailableRunId
          ? { execution_run_id: recordedUnavailableRunId }
          : {}),
      };
    }
  }

  return NextResponse.json(
    {
      change_request: cr,
      execution,
    },
    { status: 201 }
  );
}
