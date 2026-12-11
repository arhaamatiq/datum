import fs from "node:fs/promises";
import path from "node:path";
import { NextRequest, NextResponse } from "next/server";
import { pool } from "@/db";
import { generateParametricStl } from "@/lib/stlGenerator";

export const dynamic = "force-dynamic";

export async function GET(
  _req: NextRequest,
  context: { params: Promise<{ revisionId: string }> }
) {
  const { revisionId } = await context.params;

  try {
    const revRes = await pool.query<{
      id: string;
      version: number;
      stl_path: string | null;
      family: string;
      slug: string;
    }>(
      `SELECT r.id, r.version, r.stl_path, a.family, a.slug
       FROM revisions r
       JOIN assemblies a ON a.id = r.assembly_id
       WHERE r.id = $1::uuid
       LIMIT 1`,
      [revisionId]
    );

    if (revRes.rows.length === 0) {
      return NextResponse.json({ error: "Revision not found" }, { status: 404 });
    }
    const rev = revRes.rows[0];

    // 1. If a real OCCT/SOLIDWORKS exported STL exists on disk inside workspace, stream it
    if (rev.stl_path) {
      const repoRoot = path.resolve(process.cwd(), "../..");
      const candidates = [
        path.isAbsolute(rev.stl_path)
          ? rev.stl_path
          : path.resolve(repoRoot, rev.stl_path),
        path.resolve(process.cwd(), rev.stl_path),
      ];
      for (const candidate of candidates) {
        try {
          const stat = await fs.stat(candidate);
          if (stat.isFile() && stat.size > 84) {
            const bytes = await fs.readFile(candidate);
            return new NextResponse(bytes, {
              status: 200,
              headers: {
                "Content-Type": "model/stl",
                "Content-Disposition": `inline; filename="${rev.slug}_v${rev.version}.stl"`,
                "X-Artifact-Source": "occt-disk",
                "Cache-Control": "public, max-age=60",
              },
            });
          }
        } catch {
          // Fall through to parametric STL generator
        }
      }
    }

    // 2. Synthesize dimensionally accurate binary STL from live revision parameters
    const paramsRes = await pool.query<{
      component_key: string;
      param_name: string;
      value: number;
    }>(
      `SELECT c.component_key, p.param_name, p.value
       FROM parameters p
       JOIN components c ON c.id = p.component_id
       WHERE p.revision_id = $1::uuid`,
      [revisionId]
    );

    const paramMap: Record<string, number> = {};
    for (const row of paramsRes.rows) {
      paramMap[`${row.component_key}.${row.param_name}`] = row.value;
    }

    const stlBuffer = generateParametricStl(
      rev.family,
      rev.slug,
      rev.version,
      paramMap
    );

    return new NextResponse(new Uint8Array(stlBuffer), {
      status: 200,
      headers: {
        "Content-Type": "model/stl",
        "Content-Disposition": `inline; filename="${rev.slug}_v${rev.version}.stl"`,
        "X-Artifact-Source": "synthetic-preview",
        "Cache-Control": "no-cache",
      },
    });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to serve STL artifact" },
      { status: 500 }
    );
  }
}
