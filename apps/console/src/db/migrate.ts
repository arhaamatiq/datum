import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { Client } from "pg";

const MIGRATION_LOCK_KEY = 742819042;
const DEFAULT_DATABASE_URL =
  "postgres://datum:datum_dev@localhost:55442/datum?sslmode=disable";

function sha256(content: string): string {
  return crypto.createHash("sha256").update(content, "utf8").digest("hex");
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function runMigrations(options?: {
  databaseUrl?: string;
  migrationsDir?: string;
  quiet?: boolean;
}): Promise<{ applied: string[]; skipped: string[] }> {
  const databaseUrl =
    options?.databaseUrl || process.env.DATABASE_URL || DEFAULT_DATABASE_URL;
  const migrationsDir =
    options?.migrationsDir ||
    path.resolve(process.cwd(), "drizzle");
  const delayMs = Number(process.env.DATUM_MIGRATE_DELAY_MS ?? 0);
  const quiet = options?.quiet ?? false;

  const client = new Client({ connectionString: databaseUrl });
  await client.connect();

  const applied: string[] = [];
  const skipped: string[] = [];

  try {
    // Acquire global session-level PostgreSQL advisory lock so concurrent
    // migration processes serialize safely without DDL races. If a process
    // crashes mid-migration, Postgres automatically releases this lock and
    // rolls back the active transaction.
    await client.query("SELECT pg_advisory_lock($1)", [MIGRATION_LOCK_KEY]);

    await client.query(`
      CREATE TABLE IF NOT EXISTS schema_migrations (
        version    TEXT PRIMARY KEY,
        checksum   TEXT NOT NULL,
        applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
      );
    `);

    const entries = await fs.readdir(migrationsDir);
    const sqlFiles = entries
      .filter((name) => name.endsWith(".sql"))
      .sort((a, b) => a.localeCompare(b));

    const existingResult = await client.query<{
      version: string;
      checksum: string;
    }>("SELECT version, checksum FROM schema_migrations ORDER BY version ASC");

    const existingMap = new Map(
      existingResult.rows.map((r) => [r.version, r.checksum])
    );

    for (const file of sqlFiles) {
      const fullPath = path.join(migrationsDir, file);
      const sqlContent = await fs.readFile(fullPath, "utf8");
      const checksum = sha256(sqlContent);
      const prevChecksum = existingMap.get(file);

      if (prevChecksum) {
        if (prevChecksum !== checksum) {
          throw new Error(
            `Migration checksum mismatch for ${file}: expected ${prevChecksum}, got ${checksum}`
          );
        }
        skipped.push(file);
        continue;
      }

      if (!quiet) {
        console.log(`[migrate] applying ${file}...`);
      }

      await client.query("BEGIN");
      try {
        await client.query(sqlContent);

        // Optional delay hook used by scripts/test_migrations.py to test SIGKILL
        // mid-transaction rollback and clean recovery without corrupting schema.
        if (delayMs > 0) {
          await sleep(delayMs);
        }

        await client.query(
          "INSERT INTO schema_migrations (version, checksum) VALUES ($1, $2)",
          [file, checksum]
        );
        await client.query("COMMIT");
        applied.push(file);
        if (!quiet) {
          console.log(`[migrate] applied ${file} (${checksum.slice(0, 12)})`);
        }
      } catch (err) {
        await client.query("ROLLBACK");
        throw err;
      }
    }

    return { applied, skipped };
  } finally {
    try {
      await client.query("SELECT pg_advisory_unlock($1)", [MIGRATION_LOCK_KEY]);
    } catch {
      // Connection may already be closed
    }
    await client.end();
  }
}

// Direct CLI execution
if (require.main === module) {
  runMigrations()
    .then((res) => {
      console.log(
        `[migrate] complete: ${res.applied.length} applied, ${res.skipped.length} skipped`
      );
      process.exit(0);
    })
    .catch((err) => {
      console.error("[migrate] failed:", err);
      process.exit(1);
    });
}
