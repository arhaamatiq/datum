import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { pool } from "@/db";
import { extractSession } from "@/lib/auth";

export const dynamic = "force-dynamic";

const restoreSchema = z.object({
  target_revision_id: z.string().uuid(),
  comment: z.string().max(1000).optional().default(""),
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
        error: "Reviewer role required to restore a previous assembly revision",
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

  const parsed = restoreSchema.safeParse(body);
  if (!parsed.success) {
    return NextResponse.json(
      { error: "Invalid restore payload", details: parsed.error.flatten() },
      { status: 400 }
    );
  }

  try {
    const res = await pool.query(
      `SELECT * FROM fn_restore_revision_atomic($1::uuid, $2::uuid, $3, $4)`,
      [id, parsed.data.target_revision_id, session.user, parsed.data.comment]
    );
    return NextResponse.json({
      restored: res.rows[0],
      reviewer: session.user,
    });
  } catch (err: unknown) {
    const pgCode = (err as { code?: string })?.code;
    const msg = err instanceof Error ? err.message : "Restore failed";
    if (pgCode === "P0002") {
      return NextResponse.json({ error: msg }, { status: 404 });
    }
    if (pgCode === "22023") {
      return NextResponse.json({ error: msg }, { status: 422 });
    }
    return NextResponse.json({ error: msg }, { status: 500 });
  }
}
