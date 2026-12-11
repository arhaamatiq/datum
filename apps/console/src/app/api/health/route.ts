import { NextResponse } from "next/server";
import { pool } from "@/db";

export const dynamic = "force-dynamic";

export async function GET() {
  const t0 = performance.now();
  try {
    const res = await pool.query("SELECT NOW() AS server_time");
    return NextResponse.json({
      status: "ok",
      database_ok: true,
      server_time: res.rows[0]?.server_time,
      latency_ms: Number((performance.now() - t0).toFixed(2)),
    });
  } catch (err) {
    return NextResponse.json(
      {
        status: "degraded",
        database_ok: false,
        error: err instanceof Error ? err.message : "database error",
      },
      { status: 503 }
    );
  }
}
