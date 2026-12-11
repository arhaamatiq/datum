import { NextRequest, NextResponse } from "next/server";
import { pool } from "@/db";

export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const t0 = performance.now();
  const { id } = await context.params;
  const componentKey = new URL(req.url).searchParams.get("componentKey");

  if (!componentKey) {
    return NextResponse.json(
      { error: "componentKey query parameter is required" },
      { status: 400 }
    );
  }

  try {
    const res = await pool.query(
      `SELECT
         component_id,
         component_key,
         component_name,
         owner_group,
         material,
         depth,
         constraint_kind,
         min_clearance_mm,
         tolerance_mm,
         impact_path,
         via_params
       FROM fn_component_impact_tree($1::uuid, $2)
       ORDER BY depth ASC, component_key ASC`,
      [id, componentKey]
    );

    const queryMs = Number((performance.now() - t0).toFixed(2));
    return NextResponse.json(
      {
        assembly_id: id,
        origin_component_key: componentKey,
        impacted: res.rows,
        count: res.rows.length,
        query_ms: queryMs,
      },
      { headers: { "X-Query-Time-Ms": String(queryMs) } }
    );
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Impact query failed" },
      { status: 500 }
    );
  }
}
