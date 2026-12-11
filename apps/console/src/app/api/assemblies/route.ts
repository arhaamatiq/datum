import { NextRequest, NextResponse } from "next/server";
import { desc, eq } from "drizzle-orm";
import { db } from "@/db";
import { assemblies } from "@/db/schema";

export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const t0 = performance.now();
  const { searchParams } = new URL(req.url);
  const status = searchParams.get("status") ?? "active";
  const limit = Math.min(200, Math.max(1, Number(searchParams.get("limit") ?? 50)));

  try {
    const rows =
      status === "all"
        ? await db
            .select()
            .from(assemblies)
            .orderBy(desc(assemblies.updatedAt))
            .limit(limit)
        : await db
            .select()
            .from(assemblies)
            .where(eq(assemblies.status, status))
            .orderBy(desc(assemblies.updatedAt))
            .limit(limit);

    const queryMs = Number((performance.now() - t0).toFixed(2));
    return NextResponse.json(
      {
        assemblies: rows.map((a) => ({
          id: a.id,
          slug: a.slug,
          name: a.name,
          family: a.family,
          backend: a.backend,
          source_path: a.sourcePath,
          current_revision_id: a.currentRevisionId,
          current_version: a.currentVersion,
          status: a.status,
          created_at: a.createdAt.toISOString(),
          updated_at: a.updatedAt.toISOString(),
        })),
        count: rows.length,
        query_ms: queryMs,
      },
      { headers: { "X-Query-Time-Ms": String(queryMs) } }
    );
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to list assemblies" },
      { status: 500 }
    );
  }
}
