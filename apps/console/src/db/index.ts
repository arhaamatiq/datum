import { drizzle } from "drizzle-orm/node-postgres";
import { Pool } from "pg";
import * as schema from "./schema";

const DEFAULT_DATABASE_URL =
  "postgres://datum:datum_dev@localhost:55442/datum?sslmode=disable";

declare global {
  // eslint-disable-next-line no-var
  var __datumPgPool: Pool | undefined;
}

export function getDatabaseUrl(): string {
  return process.env.DATABASE_URL || DEFAULT_DATABASE_URL;
}

export function getPool(): Pool {
  if (!globalThis.__datumPgPool) {
    globalThis.__datumPgPool = new Pool({
      connectionString: getDatabaseUrl(),
      max: Number(process.env.PG_POOL_MAX ?? 20),
      idleTimeoutMillis: 30_000,
      connectionTimeoutMillis: 5_000,
    });
  }
  return globalThis.__datumPgPool;
}

export const pool = getPool();
export const db = drizzle(pool, { schema });
export { schema };
