import { NextRequest, NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { db, pool } from "@/db";
import { validationResults } from "@/db/schema";

export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const t0 = performance.now();
  const { id } = await context.params;
  const { searchParams } = new URL(req.url);
  const onlyChanged = searchParams.get("onlyChanged") === "true";
  const onlyProtected = searchParams.get("onlyProtected") === "true";

  try {
    const whereExtra: string[] = [];
    if (onlyChanged) whereExtra.push("is_changed = TRUE");
    if (onlyProtected) whereExtra.push("is_protected = TRUE");
    const extraSql =
      whereExtra.length > 0 ? `AND ${whereExtra.join(" AND ")}` : "";

    const [revRes, paramDiffRes, checks] = await Promise.all([
      pool.query(
        `SELECT * FROM v_revision_lineage_summary WHERE revision_id = $1::uuid LIMIT 1`,
        [id]
      ),
      pool.query(
        `SELECT *
         FROM v_parameter_diff_report
         WHERE revision_id = $1::uuid
         ${extraSql}
         ORDER BY is_changed DESC, is_protected DESC, component_key ASC, param_name ASC`,
        [id]
      ),
      db
        .select()
        .from(validationResults)
        .where(eq(validationResults.revisionId, id)),
    ]);

    if (revRes.rows.length === 0) {
      return NextResponse.json({ error: "Revision not found" }, { status: 404 });
    }

    const queryMs = Number((performance.now() - t0).toFixed(2));
    return NextResponse.json(
      {
        revision: revRes.rows[0],
        parameter_diffs: paramDiffRes.rows,
        validations: checks.map((c) => ({
          id: c.id,
          revision_id: c.revisionId,
          check_name: c.checkName,
          category: c.category,
          passed: c.passed,
          expected_val: c.expectedVal,
          actual_val: c.actualVal,
          tolerance: c.tolerance,
          detail: c.detail,
          created_at: c.createdAt.toISOString(),
        })),
        summary: {
          total_params: paramDiffRes.rows.length,
          changed_params: paramDiffRes.rows.filter((r) => r.is_changed).length,
          protected_params: paramDiffRes.rows.filter((r) => r.is_protected).length,
          protected_violations: paramDiffRes.rows.filter((r) => r.protected_violated)
            .length,
          passed_checks: checks.filter((c) => c.passed).length,
          failed_checks: checks.filter((c) => !c.passed).length,
        },
        query_ms: queryMs,
      },
      { headers: { "X-Query-Time-Ms": String(queryMs) } }
    );
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to compute revision diff" },
      { status: 500 }
    );
  }
}
