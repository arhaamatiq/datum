import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { pool } from "@/db";
import { extractSession } from "@/lib/auth";
import { computeAuditHash, GENESIS_HASH } from "@/lib/audit";

export const dynamic = "force-dynamic";

const decisionSchema = z.object({
  decision: z.enum(["approved", "rejected", "rework_requested"]),
  expected_version: z.number().int().positive().optional(),
  comment: z.string().max(1500).optional().default(""),
});

export async function POST(
  req: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const session = extractSession(req);
  if (!session) {
    return NextResponse.json(
      { error: "Authentication required" },
      { status: 401 }
    );
  }
  if (session.role !== "reviewer") {
    return NextResponse.json(
      {
        error: "Reviewer role required to approve, reject, or request rework on revisions",
        current_role: session.role,
      },
      { status: 403 }
    );
  }

  const { id } = await context.params;
  let body: unknown;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body" }, { status: 400 });
  }

  const parsed = decisionSchema.safeParse(body);
  if (!parsed.success) {
    return NextResponse.json(
      { error: "Invalid decision payload", details: parsed.error.flatten() },
      { status: 400 }
    );
  }

  const { decision, expected_version, comment } = parsed.data;

  // Path 1: Approve & Commit -> atomic PL/pgSQL function with FOR UPDATE OCC check
  if (decision === "approved") {
    if (expected_version === undefined) {
      return NextResponse.json(
        { error: "expected_version is required for atomic commit" },
        { status: 400 }
      );
    }
    try {
      const res = await pool.query(
        `SELECT * FROM fn_commit_revision_atomic($1::uuid, $2, $3, $4)`,
        [id, expected_version, session.user, comment]
      );
      return NextResponse.json({
        decision: "approved",
        committed: res.rows[0],
        reviewer: session.user,
      });
    } catch (err: unknown) {
      const pgCode = (err as { code?: string })?.code;
      const msg = err instanceof Error ? err.message : "Commit failed";
      if (pgCode === "40001") {
        return NextResponse.json(
          { error: msg, code: "VERSION_CONFLICT" },
          { status: 409 }
        );
      }
      if (pgCode === "P0002") {
        return NextResponse.json({ error: msg }, { status: 404 });
      }
      if (pgCode === "22023") {
        return NextResponse.json({ error: msg }, { status: 422 });
      }
      return NextResponse.json({ error: msg }, { status: 500 });
    }
  }

  // Path 2: Reject or Request Rework -> single atomic transaction with
  // review_decisions + hash-chained audit_events + outbox_events
  const client = await pool.connect();
  try {
    await client.query("BEGIN");

    const revRes = await client.query<{
      id: string;
      assembly_id: string;
      change_request_id: string | null;
      status: string;
    }>(
      `SELECT id, assembly_id, change_request_id, status
       FROM revisions WHERE id = $1::uuid FOR UPDATE`,
      [id]
    );
    if (revRes.rows.length === 0) {
      await client.query("ROLLBACK");
      return NextResponse.json({ error: "Revision not found" }, { status: 404 });
    }
    const rev = revRes.rows[0];
    if (rev.status === "committed") {
      await client.query("ROLLBACK");
      return NextResponse.json(
        { error: "Committed revision cannot be rejected; use Restore instead" },
        { status: 422 }
      );
    }

    const asmRes = await client.query<{ id: string; slug: string }>(
      `SELECT id, slug FROM assemblies WHERE id = $1::uuid FOR UPDATE`,
      [rev.assembly_id]
    );
    const asmSlug = asmRes.rows[0]?.slug ?? rev.assembly_id;

    const newRevStatus = decision === "rejected" ? "rejected" : "rework_requested";
    await client.query(
      `UPDATE revisions SET status = $1 WHERE id = $2::uuid`,
      [newRevStatus, id]
    );

    if (rev.change_request_id) {
      await client.query(
        `UPDATE change_requests SET status = $1 WHERE id = $2::uuid`,
        [newRevStatus, rev.change_request_id]
      );
    }

    const decRes = await client.query<{ id: string }>(
      `INSERT INTO review_decisions (revision_id, change_request_id, reviewer, decision, comment)
       VALUES ($1::uuid, $2::uuid, $3, $4, $5)
       RETURNING id`,
      [id, rev.change_request_id, session.user, decision, comment]
    );

    const prevHashRes = await client.query<{ entry_hash: string }>(
      `SELECT entry_hash FROM audit_events WHERE assembly_id = $1::uuid ORDER BY seq DESC LIMIT 1`,
      [rev.assembly_id]
    );
    const prevHash = prevHashRes.rows[0]?.entry_hash ?? GENESIS_HASH;
    const taskId = rev.change_request_id ?? `review-${id}`;
    const resource = `${asmSlug}@${id}`;
    const verdict = decision === "rejected" ? "block" : "escalate";
    const policyName =
      decision === "rejected"
        ? "reviewer_rejection_gate"
        : "reviewer_rework_gate";

    const reasoning = comment || `Reviewer marked revision ${newRevStatus}`;
    const payloadObj = { decision_id: decRes.rows[0].id, decision };

    const entryHash = computeAuditHash({
      prevHash,
      assemblyId: rev.assembly_id,
      taskId,
      actor: session.user,
      toolName: "review_decision",
      resource,
      operation: decision,
      verdict,
      policyName,
      reasoning,
      payload: payloadObj,
    });

    const auditRes = await client.query<{ id: string }>(
      `INSERT INTO audit_events (
         assembly_id, revision_id, task_id, actor, tool_name, resource,
         operation, verdict, policy_name, reasoning, payload_json, prev_hash, entry_hash
       )
       VALUES ($1::uuid, $2::uuid, $3, $4, 'review_decision', $5, $6, $7, $8, $9, $10::jsonb, $11, $12)
       RETURNING id`,
      [
        rev.assembly_id,
        id,
        taskId,
        session.user,
        resource,
        decision,
        verdict,
        policyName,
        reasoning,
        JSON.stringify(payloadObj),
        prevHash,
        entryHash,
      ]
    );

    const eventType =
      decision === "rejected" ? "revision.rejected" : "revision.rework_requested";
    const outboxRes = await client.query<{ id: string }>(
      `INSERT INTO outbox_events (event_type, aggregate_id, payload_json)
       VALUES ($1, $2::uuid, $3::jsonb)
       RETURNING id`,
      [
        eventType,
        rev.assembly_id,
        JSON.stringify({
          assembly_id: rev.assembly_id,
          assembly_slug: asmSlug,
          revision_id: id,
          decision,
          reviewer: session.user,
          comment,
          decision_id: decRes.rows[0].id,
          audit_event_id: auditRes.rows[0].id,
        }),
      ]
    );

    await client.query("COMMIT");

    return NextResponse.json({
      decision,
      revision_id: id,
      status: newRevStatus,
      decision_id: decRes.rows[0].id,
      audit_event_id: auditRes.rows[0].id,
      outbox_id: Number(outboxRes.rows[0].id),
      reviewer: session.user,
    });
  } catch (err) {
    await client.query("ROLLBACK");
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to record decision" },
      { status: 500 }
    );
  } finally {
    client.release();
  }
}
