import { NextRequest, NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { db, pool } from "@/db";
import { revisions } from "@/db/schema";
import { verifyAuditChain } from "@/lib/audit";

export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const t0 = performance.now();
  const { id } = await context.params;
  const { searchParams } = new URL(req.url);
  const verdict = searchParams.get("verdict");
  const scope = searchParams.get("scope") ?? "assembly"; // "assembly" | "revision"
  const limit = Math.min(200, Math.max(1, Number(searchParams.get("limit") ?? 50)));

  try {
    const revRows = await db
      .select({ id: revisions.id, assemblyId: revisions.assemblyId })
      .from(revisions)
      .where(eq(revisions.id, id))
      .limit(1);

    if (revRows.length === 0) {
      return NextResponse.json({ error: "Revision not found" }, { status: 404 });
    }

    const assemblyId = revRows[0].assemblyId;

    const filterClauses = ["assembly_id = $1::uuid"];
    const eventParams: unknown[] = [assemblyId];

    if (scope === "revision") {
      eventParams.push(id);
      filterClauses.push(`revision_id = $${eventParams.length}::uuid`);
    }
    if (verdict && verdict !== "all") {
      eventParams.push(verdict);
      filterClauses.push(`verdict = $${eventParams.length}`);
    }
    eventParams.push(limit);

    const [summaryRes, eventsRes, chainWindowRes] = await Promise.all([
      pool.query(
        `SELECT
           assembly_id,
           actor,
           policy_name,
           allow_count::int,
           block_count::int,
           escalate_count::int,
           total_events::int,
           last_event_at
         FROM v_authorization_audit_summary
         WHERE assembly_id = $1::uuid
         ORDER BY total_events DESC
         LIMIT 50`,
        [assemblyId]
      ),
      pool.query(
        `SELECT
           id, seq::bigint AS seq, assembly_id, revision_id, task_id, actor,
           tool_name, resource, operation, verdict, policy_name, reasoning,
           payload_json, prev_hash, entry_hash, created_at
         FROM audit_events
         WHERE ${filterClauses.join(" AND ")}
         ORDER BY seq DESC
         LIMIT $${eventParams.length}`,
        eventParams
      ),
      // Verify contiguous tail window (up to 50 events) of assembly's hash chain in O(1)
      pool.query(
        `SELECT
           id, seq::bigint AS seq, assembly_id, task_id, actor, tool_name,
           resource, operation, verdict, policy_name, reasoning, payload_json,
           prev_hash, entry_hash
         FROM audit_events
         WHERE assembly_id = $1::uuid
         ORDER BY seq DESC
         LIMIT 50`,
        [assemblyId]
      ),
    ]);

    const chainAsc = [...chainWindowRes.rows].reverse().map((r) => ({
      id: r.id,
      seq: Number(r.seq),
      assemblyId: r.assembly_id,
      taskId: r.task_id,
      actor: r.actor,
      toolName: r.tool_name,
      resource: r.resource,
      operation: r.operation,
      verdict: r.verdict,
      policyName: r.policy_name,
      reasoning: r.reasoning ?? "",
      payloadJson: r.payload_json ?? {},
      prevHash: r.prev_hash,
      entryHash: r.entry_hash,
    }));

    const chainVerification = verifyAuditChain(chainAsc);
    const queryMs = Number((performance.now() - t0).toFixed(2));

    return NextResponse.json(
      {
        assembly_id: assemblyId,
        revision_id: id,
        summary: summaryRes.rows,
        events: eventsRes.rows.map((r) => ({ ...r, seq: Number(r.seq) })),
        chain_verification: chainVerification,
        query_ms: queryMs,
      },
      { headers: { "X-Query-Time-Ms": String(queryMs) } }
    );
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to load audit trail" },
      { status: 500 }
    );
  }
}
