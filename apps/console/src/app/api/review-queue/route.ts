import { NextRequest, NextResponse } from "next/server";
import { pool } from "@/db";

export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const t0 = performance.now();
  const { searchParams } = new URL(req.url);
  const status = searchParams.get("status");
  const backend = searchParams.get("backend");
  const assemblyId = searchParams.get("assemblyId");
  const limit = Math.min(200, Math.max(1, Number(searchParams.get("limit") ?? 50)));
  const offset = Math.max(0, Number(searchParams.get("offset") ?? 0));

  const where: string[] = [];
  const params: unknown[] = [];

  if (status && status !== "all") {
    params.push(status);
    where.push(`revision_status = $${params.length}`);
  }
  if (backend && backend !== "all") {
    params.push(backend);
    where.push(`revision_backend = $${params.length}`);
  }
  if (assemblyId) {
    params.push(assemblyId);
    where.push(`assembly_id = $${params.length}::uuid`);
  }

  const whereSql = where.length > 0 ? `WHERE ${where.join(" AND ")}` : "";
  params.push(limit, offset);

  const sqlQuery = `
    SELECT *
    FROM v_assembly_review_queue
    ${whereSql}
    ORDER BY revision_created_at DESC
    LIMIT $${params.length - 1}
    OFFSET $${params.length}
  `;

  try {
    const result = await pool.query(sqlQuery, params);
    const queryMs = Number((performance.now() - t0).toFixed(2));
    return NextResponse.json(
      {
        items: result.rows,
        count: result.rows.length,
        limit,
        offset,
        query_ms: queryMs,
      },
      { headers: { "X-Query-Time-Ms": String(queryMs) } }
    );
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to load review queue" },
      { status: 500 }
    );
  }
}
