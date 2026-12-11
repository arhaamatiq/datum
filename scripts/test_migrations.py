#!/usr/bin/env python3
"""
Migration Concurrency, Crash-Recovery, Trigger, and Atomic OCC Verification Suite.

Proves:
  1. Concurrent Migrations: 8 parallel migration processes against a fresh database
     serialize cleanly via pg_advisory_lock with zero DDL races.
  2. Mid-Migration Interruption & Recovery: SIGKILL mid-transaction leaves zero
     partial DDL (PostgreSQL rolls back uncommitted DDL and auto-releases the
     session advisory lock), and subsequent migration completes cleanly.
  3. Append-Only Audit Enforcement: UPDATE, DELETE, and TRUNCATE on audit_events
     are rejected with SQLSTATE 42501.
  4. Optimistic Concurrency Control: 2 concurrent fn_commit_revision_atomic()
     calls expecting the same base version allow exactly 1 commit and reject the
     stale competitor with SQLSTATE 40001.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg

REPO_ROOT = Path(__file__).resolve().parent.parent
CONSOLE_DIR = REPO_ROOT / "apps" / "console"
DEFAULT_ADMIN_URL = "postgres://datum:datum_dev@localhost:55442/postgres?sslmode=disable"
TEST_DB = "datum_migration_test"


def replace_db_name(url: str, new_db: str) -> str:
    parsed = urlparse(url)
    return urlunparse(parsed._replace(path=f"/{new_db}"))


def recreate_test_db(admin_url: str, db_name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (db_name,),
            )
            cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
            cur.execute(f'CREATE DATABASE "{db_name}"')


def drop_test_db(admin_url: str, db_name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (db_name,),
            )
            cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')


def assert_full_schema(db_url: str) -> None:
    expected_tables = {
        "assemblies",
        "components",
        "component_dependencies",
        "parameters",
        "change_requests",
        "revisions",
        "execution_runs",
        "validation_results",
        "audit_events",
        "review_decisions",
        "outbox_events",
        "schema_migrations",
    }
    expected_views = {
        "v_assembly_review_queue",
        "v_revision_lineage_summary",
        "v_parameter_diff_report",
        "v_authorization_audit_summary",
    }
    expected_funcs = {
        "fn_component_impact_tree",
        "fn_commit_revision_atomic",
        "fn_restore_revision_atomic",
        "fn_compute_audit_hash",
    }

    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
            )
            tables = {r[0] for r in cur.fetchall()}
            assert expected_tables.issubset(tables), f"Missing tables: {expected_tables - tables}"

            cur.execute(
                "SELECT table_name FROM information_schema.views WHERE table_schema = 'public'"
            )
            views = {r[0] for r in cur.fetchall()}
            assert expected_views.issubset(views), f"Missing views: {expected_views - views}"

            cur.execute(
                "SELECT routine_name FROM information_schema.routines WHERE routine_schema = 'public'"
            )
            funcs = {r[0] for r in cur.fetchall()}
            assert expected_funcs.issubset(funcs), f"Missing functions: {expected_funcs - funcs}"

            cur.execute("SELECT version FROM schema_migrations ORDER BY version")
            versions = [r[0] for r in cur.fetchall()]
            assert versions == [
                "0001_initial_schema.sql",
                "0002_views_functions.sql",
            ], f"Unexpected schema_migrations rows: {versions}"


def test_concurrent_migrations(admin_url: str, test_url: str) -> None:
    print("[1/4] Testing 8 parallel concurrent migration processes...")
    recreate_test_db(admin_url, TEST_DB)

    env = os.environ.copy()
    env["DATABASE_URL"] = test_url
    env.pop("DATUM_MIGRATE_DELAY_MS", None)

    procs: list[subprocess.Popen[str]] = []
    t0 = time.perf_counter()
    for _ in range(8):
        p = subprocess.Popen(
            ["npx", "tsx", "src/db/migrate.ts"],
            cwd=str(CONSOLE_DIR),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        procs.append(p)

    failures = []
    applied_counts = []
    for idx, p in enumerate(procs):
        out, err = p.communicate(timeout=60)
        if p.returncode != 0:
            failures.append((idx, p.returncode, out, err))
        else:
            if "2 applied, 0 skipped" in out:
                applied_counts.append(idx)

    elapsed = time.perf_counter() - t0
    assert not failures, f"Concurrent migration failures: {failures}"
    assert len(applied_counts) == 1, (
        f"Expected exactly 1 winner applying migrations under advisory lock, got {len(applied_counts)}"
    )
    assert_full_schema(test_url)
    print(
        f"  PASS: All 8 concurrent processes exited 0 in {elapsed:.2f}s "
        f"(1 applied, 7 serialized & cleanly skipped)."
    )


def test_interrupted_migration_recovery(admin_url: str, test_url: str) -> None:
    print("[2/4] Testing SIGKILL mid-migration interruption & clean recovery...")
    recreate_test_db(admin_url, TEST_DB)

    env = os.environ.copy()
    env["DATABASE_URL"] = test_url
    env["DATUM_MIGRATE_DELAY_MS"] = "1200"

    proc = subprocess.Popen(
        ["npx", "tsx", "src/db/migrate.ts"],
        cwd=str(CONSOLE_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        start_new_session=True,
    )

    killed_mid_0002 = False
    assert proc.stdout is not None
    deadline = time.time() + 30
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        if "applying 0002_views_functions.sql" in line:
            time.sleep(0.25)
            # SIGKILL the entire process group (npx + tsx + node) mid-transaction!
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            proc.wait(timeout=10)
            killed_mid_0002 = True
            break

    assert killed_mid_0002, "Failed to intercept migration 0002 mid-transaction"
    # Give Postgres a brief moment to close the dead TCP backend & roll back
    time.sleep(0.4)

    # Verify rollback integrity: 0001 committed, 0002 rolled back with zero partial views
    with psycopg.connect(test_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT version FROM schema_migrations ORDER BY version")
            applied_before = [r[0] for r in cur.fetchall()]
            assert applied_before == ["0001_initial_schema.sql"], (
                f"Expected only 0001 committed before SIGKILL, got {applied_before}"
            )
            cur.execute(
                "SELECT COUNT(*) FROM information_schema.views WHERE table_schema = 'public' AND table_name = 'v_assembly_review_queue'"
            )
            view_count = cur.fetchone()[0]
            assert view_count == 0, "Partial view leaked after SIGKILL rollback!"

    # Now re-run migrator normally and prove clean recovery
    env_clean = os.environ.copy()
    env_clean["DATABASE_URL"] = test_url
    env_clean.pop("DATUM_MIGRATE_DELAY_MS", None)

    res = subprocess.run(
        ["npx", "tsx", "src/db/migrate.ts"],
        cwd=str(CONSOLE_DIR),
        env=env_clean,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, f"Recovery migration failed: {res.stdout}\n{res.stderr}"
    assert "1 applied, 1 skipped" in res.stdout, f"Unexpected recovery output: {res.stdout}"
    assert_full_schema(test_url)
    print("  PASS: SIGKILL rolled back uncommitted 0002 cleanly; recovery run applied 0002 with zero corruption.")


def test_append_only_audit_trigger(test_url: str) -> None:
    print("[3/4] Testing append-only audit_events trigger (UPDATE/DELETE/TRUNCATE blocked)...")
    with psycopg.connect(test_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO assemblies (slug, name, family, backend)
                VALUES ('trigger-test-asm', 'Trigger Test', 'test', 'opencascade')
                RETURNING id
                """
            )
            asm_id = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO audit_events (
                    assembly_id, task_id, actor, tool_name, resource, operation,
                    verdict, policy_name, reasoning, prev_hash, entry_hash
                )
                VALUES (%s, 't1', 'agent', 'modify', 'res', 'write', 'block', 'pol', 'denied', %s, %s)
                RETURNING id
                """,
                (asm_id, "0" * 64, "a" * 64),
            )
            ev_id = cur.fetchone()[0]
        conn.commit()

        for label, stmt, params in [
            ("UPDATE", "UPDATE audit_events SET verdict = 'allow' WHERE id = %s", (ev_id,)),
            ("DELETE", "DELETE FROM audit_events WHERE id = %s", (ev_id,)),
            ("TRUNCATE", "TRUNCATE audit_events", None),
        ]:
            blocked_code = None
            try:
                with conn.cursor() as cur:
                    if params:
                        cur.execute(stmt, params)
                    else:
                        cur.execute(stmt)
                conn.commit()
            except psycopg.Error as exc:
                blocked_code = exc.sqlstate
                conn.rollback()
            assert blocked_code == "42501", (
                f"Expected SQLSTATE 42501 on {label} audit_events, got {blocked_code}"
            )
    print("  PASS: UPDATE, DELETE, and TRUNCATE on audit_events all rejected with SQLSTATE 42501.")


def test_concurrent_occ_commit(test_url: str) -> None:
    print("[4/4] Testing concurrent fn_commit_revision_atomic() optimistic concurrency race...")
    with psycopg.connect(test_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO assemblies (slug, name, family, backend, current_version)
                VALUES ('occ-race-asm', 'OCC Race Assembly', 'test', 'opencascade', 1)
                RETURNING id
                """
            )
            asm_id = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, version, backend, status, created_by)
                VALUES (%s, 1, 'opencascade', 'committed', 'seed')
                RETURNING id
                """,
                (asm_id,),
            )
            base_id = cur.fetchone()[0]
            cur.execute("UPDATE assemblies SET current_revision_id = %s WHERE id = %s", (base_id, asm_id))
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, created_by)
                VALUES (%s, %s, 2, 'opencascade', 'staged', 'agent-a')
                RETURNING id
                """,
                (asm_id, base_id),
            )
            rev_a = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, created_by)
                VALUES (%s, %s, 2, 'opencascade', 'staged', 'agent-b')
                RETURNING id
                """,
                (asm_id, base_id),
            )
            rev_b = cur.fetchone()[0]
        conn.commit()

    barrier = threading.Barrier(2)
    results: list[tuple[str, str | None]] = []
    lock = threading.Lock()

    def worker(rev_id, reviewer_name: str) -> None:
        with psycopg.connect(test_url) as c:
            barrier.wait()
            try:
                with c.cursor() as cur:
                    cur.execute(
                        "SELECT new_version FROM fn_commit_revision_atomic(%s, 1, %s, 'race test')",
                        (rev_id, reviewer_name),
                    )
                    new_ver = cur.fetchone()[0]
                c.commit()
                with lock:
                    results.append(("ok", str(new_ver)))
            except psycopg.Error as exc:
                c.rollback()
                with lock:
                    results.append(("err", exc.sqlstate))

    t1 = threading.Thread(target=worker, args=(rev_a, "rev-1@datum.eng"))
    t2 = threading.Thread(target=worker, args=(rev_b, "rev-2@datum.eng"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    ok_count = sum(1 for k, _ in results if k == "ok")
    conflict_count = sum(1 for k, code in results if k == "err" and code == "40001")
    assert ok_count == 1 and conflict_count == 1, f"Unexpected OCC race results: {results}"
    print("  PASS: Concurrent commit race allowed exactly 1 commit (v1->v2) and rejected competitor with 40001.")


def main() -> int:
    base_url = os.environ.get("DATABASE_URL", DEFAULT_ADMIN_URL)
    admin_url = replace_db_name(base_url, "postgres")
    test_url = replace_db_name(base_url, TEST_DB)

    try:
        test_concurrent_migrations(admin_url, test_url)
        test_interrupted_migration_recovery(admin_url, test_url)
        test_append_only_audit_trigger(test_url)
        test_concurrent_occ_commit(test_url)
        print("\nALL MIGRATION & TRANSACTION INTEGRITY TESTS PASSED.")
        return 0
    finally:
        try:
            drop_test_db(admin_url, TEST_DB)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
