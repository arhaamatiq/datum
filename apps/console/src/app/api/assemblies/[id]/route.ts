import { NextRequest, NextResponse } from "next/server";
import { eq, desc } from "drizzle-orm";
import { db, pool } from "@/db";
import { assemblies, changeRequests, components } from "@/db/schema";

export const dynamic = "force-dynamic";

const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function GET(
  req: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const t0 = performance.now();
  const { id } = await context.params;
  const { searchParams } = new URL(req.url);
  const revLimit = Math.min(100, Math.max(1, Number(searchParams.get("limit") ?? 25)));

  try {
    const asmRows = UUID_RE.test(id)
      ? await db.select().from(assemblies).where(eq(assemblies.id, id)).limit(1)
      : await db.select().from(assemblies).where(eq(assemblies.slug, id)).limit(1);

    if (asmRows.length === 0) {
      return NextResponse.json({ error: "Assembly not found" }, { status: 404 });
    }
    const asm = asmRows[0];

    const [compRows, depRes, lineageRes, crRows, runsRes] = await Promise.all([
      db
        .select()
        .from(components)
        .where(eq(components.assemblyId, asm.id)),
      pool.query(
        `SELECT
           cd.id,
           cd.source_component_id,
           cs.component_key AS source_key,
           cd.target_component_id,
           ct.component_key AS target_key,
           cd.constraint_kind,
           cd.params_json,
           cd.min_clearance_mm,
           cd.tolerance_mm
         FROM component_dependencies cd
         JOIN components cs ON cs.id = cd.source_component_id
         JOIN components ct ON ct.id = cd.target_component_id
         WHERE cd.assembly_id = $1::uuid`,
        [asm.id]
      ),
      pool.query(
        `SELECT *
         FROM v_revision_lineage_summary
         WHERE assembly_id = $1::uuid
         ORDER BY created_at DESC
         LIMIT $2`,
        [asm.id, revLimit]
      ),
      db
        .select()
        .from(changeRequests)
        .where(eq(changeRequests.assemblyId, asm.id))
        .orderBy(desc(changeRequests.createdAt))
        .limit(20),
      pool.query(
        `SELECT er.*
         FROM execution_runs er
         JOIN change_requests cr ON cr.id = er.change_request_id
         WHERE cr.assembly_id = $1::uuid
         ORDER BY er.started_at DESC
         LIMIT 20`,
        [asm.id]
      ),
    ]);

    const queryMs = Number((performance.now() - t0).toFixed(2));
    return NextResponse.json(
      {
        assembly: {
          id: asm.id,
          slug: asm.slug,
          name: asm.name,
          family: asm.family,
          backend: asm.backend,
          source_path: asm.sourcePath,
          current_revision_id: asm.currentRevisionId,
          current_version: asm.currentVersion,
          status: asm.status,
          created_at: asm.createdAt.toISOString(),
          updated_at: asm.updatedAt.toISOString(),
        },
        components: compRows.map((c) => ({
          id: c.id,
          assembly_id: c.assemblyId,
          component_key: c.componentKey,
          name: c.name,
          owner_group: c.ownerGroup,
          material: c.material,
          metadata_json: c.metadataJson,
        })),
        dependencies: depRes.rows,
        revisions: lineageRes.rows,
        change_requests: crRows.map((cr) => ({
          id: cr.id,
          assembly_id: cr.assemblyId,
          title: cr.title,
          prompt: cr.prompt,
          requester: cr.requester,
          status: cr.status,
          allowed_components_json: cr.allowedComponentsJson,
          allowed_params_json: cr.allowedParamsJson,
          base_revision_id: cr.baseRevisionId,
          base_version: cr.baseVersion,
          created_at: cr.createdAt.toISOString(),
        })),
        execution_runs: runsRes.rows,
        query_ms: queryMs,
      },
      { headers: { "X-Query-Time-Ms": String(queryMs) } }
    );
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to load assembly" },
      { status: 500 }
    );
  }
}
