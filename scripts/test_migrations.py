#!/usr/bin/env python3
"""
Migration Concurrency, Crash-Recovery, Trigger, Hardened Commit/Restore Guards,
Canonical Audit Hash, Revision-Scoped Queue, and Least-Privilege Auth Suite.

Proves:
  1. Concurrent Migrations: 8 parallel migration processes against a fresh database
     serialize cleanly via pg_advisory_lock with zero DDL races (0001..0003).
  2. Mid-Migration Interruption & Recovery: SIGKILL mid-transaction leaves zero
     partial DDL (PostgreSQL rolls back uncommitted DDL and auto-releases the
     session advisory lock), and subsequent migration completes cleanly + idempotently.
  3. Append-Only Audit Enforcement: UPDATE, DELETE, and TRUNCATE on audit_events
     are rejected with SQLSTATE 42501.
  4. Optimistic Concurrency Control: 2 concurrent fn_commit_revision_atomic()
     calls expecting the same base version allow exactly 1 commit and reject the
     stale competitor with SQLSTATE 40001.
  5. Hardened Commit & Restore Guards (P0-7):
     - stale lineage commit rejected with SQLSTATE 40001 even with current version
     - unvalidated (validation_passed=false) commit rejected with SQLSTATE 22023
     - restoring a rejected/failed revision rejected with SQLSTATE 22023
     - restoring a committed/superseded revision succeeds cleanly
  6. Canonical Audit Hash & Revision-Scoped Queue (P1-10, P1-11):
     - fn_compute_audit_hash covers reasoning & payload_json, blocks '|' injection,
       and matches TypeScript computeAuditHash bit-for-bit
     - v_assembly_review_queue scopes latest_auth_denial_* strictly to r.id while
       exposing assembly_block_count as assembly-level total
  7. Fail-Closed Auth & Least-Privilege Default Session (P1-9):
     - production without DATUM_AUTH_SECRET fails closed
     - anonymous GET /api/auth/session returns 'engineer' role (403 on commit)
     - reviewer elevation requires explicit elevation_key matching DATUM_REVIEWER_KEY
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg

REPO_ROOT = Path(__file__).resolve().parent.parent
CONSOLE_DIR = REPO_ROOT / "apps" / "console"
DEFAULT_ADMIN_URL = "postgres://datum:datum_dev@localhost:55442/postgres?sslmode=disable"
TEST_DB = "datum_migration_test"
EXPECTED_MIGRATIONS = [
    "0001_initial_schema.sql",
    "0002_views_functions.sql",
    "0003_harden_commit_audit.sql",
]


def replace_db_name(url: str, new_db: str) -> str:
    parsed = urlparse(url)
    return urlunparse(parsed._replace(path=f"/{new_db}"))


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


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
            assert versions == EXPECTED_MIGRATIONS, f"Unexpected schema_migrations rows: {versions}"


def test_concurrent_migrations(admin_url: str, test_url: str) -> None:
    print("[1/7] Testing 8 parallel concurrent migration processes...")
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
    expected_phrase = f"{len(EXPECTED_MIGRATIONS)} applied, 0 skipped"
    for idx, p in enumerate(procs):
        out, err = p.communicate(timeout=60)
        if p.returncode != 0:
            failures.append((idx, p.returncode, out, err))
        else:
            if expected_phrase in out:
                applied_counts.append(idx)

    elapsed = time.perf_counter() - t0
    assert not failures, f"Concurrent migration failures: {failures}"
    assert len(applied_counts) == 1, (
        f"Expected exactly 1 winner applying migrations under advisory lock, got {len(applied_counts)}"
    )
    assert_full_schema(test_url)
    print(
        f"  PASS: All 8 concurrent processes exited 0 in {elapsed:.2f}s "
        f"(1 applied {len(EXPECTED_MIGRATIONS)} migrations, 7 serialized & cleanly skipped)."
    )


def test_interrupted_migration_recovery(admin_url: str, test_url: str) -> None:
    print("[2/7] Testing SIGKILL mid-migration interruption, clean recovery & idempotency...")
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
    time.sleep(0.4)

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
    assert "2 applied, 1 skipped" in res.stdout, f"Unexpected recovery output: {res.stdout}"
    assert_full_schema(test_url)

    # Second run must be completely idempotent (0 applied, 3 skipped)
    res2 = subprocess.run(
        ["npx", "tsx", "src/db/migrate.ts"],
        cwd=str(CONSOLE_DIR),
        env=env_clean,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res2.returncode == 0, f"Idempotent re-run failed: {res2.stdout}\n{res2.stderr}"
    assert "0 applied, 3 skipped" in res2.stdout, f"Unexpected idempotent output: {res2.stdout}"
    print("  PASS: SIGKILL rolled back uncommitted 0002 cleanly; recovery applied 0002+0003 & re-run was idempotent.")


def test_append_only_audit_trigger(test_url: str) -> None:
    print("[3/7] Testing append-only audit_events trigger (UPDATE/DELETE/TRUNCATE blocked)...")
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
    print("[4/7] Testing concurrent fn_commit_revision_atomic() optimistic concurrency race...")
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
                INSERT INTO revisions (assembly_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, 1, 'opencascade', 'committed', TRUE, 'seed')
                RETURNING id
                """,
                (asm_id,),
            )
            base_id = cur.fetchone()[0]
            cur.execute("UPDATE assemblies SET current_revision_id = %s WHERE id = %s", (base_id, asm_id))
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, %s, 2, 'opencascade', 'staged', TRUE, 'agent-a')
                RETURNING id
                """,
                (asm_id, base_id),
            )
            rev_a = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, %s, 2, 'opencascade', 'staged', TRUE, 'agent-b')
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


def test_hardened_commit_and_restore_guards(test_url: str) -> None:
    print("[5/7] Testing P0-7 commit lineage (40001), validation gate (22023), and restore guards (22023)...")
    with psycopg.connect(test_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO assemblies (slug, name, family, backend, current_version)
                VALUES ('guards-test-asm', 'Guards Test Assembly', 'test', 'opencascade', 1)
                RETURNING id
                """
            )
            asm_id = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, 1, 'opencascade', 'committed', TRUE, 'seed')
                RETURNING id
                """,
                (asm_id,),
            )
            rev1_id = cur.fetchone()[0]
            cur.execute("UPDATE assemblies SET current_revision_id = %s WHERE id = %s", (rev1_id, asm_id))

            # Valid candidate v2 parented on rev1
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, %s, 2, 'opencascade', 'staged', TRUE, 'agent-ok')
                RETURNING id
                """,
                (asm_id, rev1_id),
            )
            rev2_id = cur.fetchone()[0]

            # Stale candidate also parented on rev1 (will be stale once rev2 commits!)
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, %s, 2, 'opencascade', 'staged', TRUE, 'agent-stale')
                RETURNING id
                """,
                (asm_id, rev1_id),
            )
            stale_rev_id = cur.fetchone()[0]

            # Commit rev2 -> assembly head is now rev2, version=2
            cur.execute(
                "SELECT new_version FROM fn_commit_revision_atomic(%s, 1, 'a.vance@datum.eng', 'commit v2')",
                (rev2_id,),
            )
            assert cur.fetchone()[0] == 2

            # Unvalidated candidate parented on current head rev2 (validation_passed=FALSE)
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, %s, 3, 'opencascade', 'staged', FALSE, 'agent-bad-geom')
                RETURNING id
                """,
                (asm_id, rev2_id),
            )
            unval_rev_id = cur.fetchone()[0]

            # Rejected revision + failed revision + superseded revision
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, %s, 3, 'opencascade', 'rejected', FALSE, 'agent-rej')
                RETURNING id
                """,
                (asm_id, rev2_id),
            )
            rejected_rev_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, %s, 3, 'opencascade', 'failed', FALSE, 'agent-fail')
                RETURNING id
                """,
                (asm_id, rev2_id),
            )
            failed_rev_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s, %s, 1, 'opencascade', 'superseded', TRUE, 'seed')
                RETURNING id
                """,
                (asm_id, None),
            )
            superseded_rev_id = cur.fetchone()[0]
        conn.commit()

        # 1) Stale lineage commit MUST fail with SQLSTATE 40001 even when caller passes current version=2!
        stale_code = None
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM fn_commit_revision_atomic(%s, 2, 'a.vance@datum.eng', 'stale lineage attempt')",
                    (stale_rev_id,),
                )
            conn.commit()
        except psycopg.Error as exc:
            stale_code = exc.sqlstate
            conn.rollback()
        assert stale_code == "40001", f"Expected SQLSTATE 40001 on stale lineage commit, got {stale_code}"

        # 2) Unvalidated revision (validation_passed=FALSE) MUST fail with SQLSTATE 22023!
        unval_code = None
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM fn_commit_revision_atomic(%s, 2, 'a.vance@datum.eng', 'unvalidated attempt')",
                    (unval_rev_id,),
                )
            conn.commit()
        except psycopg.Error as exc:
            unval_code = exc.sqlstate
            conn.rollback()
        assert unval_code == "22023", f"Expected SQLSTATE 22023 on unvalidated commit, got {unval_code}"

        # 3) Restoring a rejected revision MUST fail with SQLSTATE 22023!
        for label, bad_rev_id in [
            ("rejected", rejected_rev_id),
            ("failed", failed_rev_id),
            ("staged", stale_rev_id),
        ]:
            rest_code = None
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT * FROM fn_restore_revision_atomic(%s, %s, 'a.vance@datum.eng', 'bad restore')",
                        (asm_id, bad_rev_id),
                    )
                conn.commit()
            except psycopg.Error as exc:
                rest_code = exc.sqlstate
                conn.rollback()
            assert rest_code == "22023", (
                f"Expected SQLSTATE 22023 restoring {label} revision, got {rest_code}"
            )

        # 4) Restoring a previously superseded or committed revision MUST succeed!
        with conn.cursor() as cur:
            cur.execute(
                "SELECT new_version FROM fn_restore_revision_atomic(%s, %s, 'a.vance@datum.eng', 'valid rollback')",
                (asm_id, superseded_rev_id),
            )
            assert cur.fetchone()[0] == 3
            cur.execute("SELECT status FROM revisions WHERE id = %s", (superseded_rev_id,))
            assert cur.fetchone()[0] == "committed"
            # Rejected revision status must remain untouched
            cur.execute("SELECT status FROM revisions WHERE id = %s", (rejected_rev_id,))
            assert cur.fetchone()[0] == "rejected"
        conn.commit()

    print("  PASS: Stale lineage -> 40001, unvalidated commit -> 22023, rejected/failed restore -> 22023, superseded restore -> OK.")


def test_canonical_audit_hash_and_revision_scoped_queue(test_url: str) -> None:
    print("[6/7] Testing P1-10 canonical JSONB audit hash parity & P1-11 revision-scoped review queue...")
    with psycopg.connect(test_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO assemblies (slug, name, family, backend, current_version)
                VALUES ('audit-scope-asm', 'Audit Scope Assembly', 'test', 'opencascade', 1)
                RETURNING id::text
                """
            )
            asm_id = cur.fetchone()[0]

            # 1) Pipe delimiter injection immunity
            cur.execute(
                """
                SELECT
                    fn_compute_audit_hash(%s, %s::uuid, 't1', 'a|b', 'c', 'r', 'op', 'allow', 'pol'),
                    fn_compute_audit_hash(%s, %s::uuid, 't1', 'a', 'b|c', 'r', 'op', 'allow', 'pol')
                """,
                ("0" * 64, asm_id, "0" * 64, asm_id),
            )
            h_pipe_1, h_pipe_2 = cur.fetchone()
            assert h_pipe_1 != h_pipe_2, "Pipe delimiter injection collision detected in fn_compute_audit_hash!"

            # 2) Reasoning & payload_json coverage
            payload_a = json.dumps({"step": 1, "z": True, "aa": "<ok>&\"pipe|\""})
            payload_b = json.dumps({"step": 2, "z": True, "aa": "<ok>&\"pipe|\""})
            cur.execute(
                """
                SELECT
                    fn_compute_audit_hash(%s, %s::uuid, 't1', 'actor', 'tool', 'res', 'op', 'allow', 'pol', 'reason A', %s::jsonb),
                    fn_compute_audit_hash(%s, %s::uuid, 't1', 'actor', 'tool', 'res', 'op', 'allow', 'pol', 'reason B', %s::jsonb),
                    fn_compute_audit_hash(%s, %s::uuid, 't1', 'actor', 'tool', 'res', 'op', 'allow', 'pol', 'reason A', %s::jsonb)
                """,
                ("0" * 64, asm_id, payload_a, "0" * 64, asm_id, payload_a, "0" * 64, asm_id, payload_b),
            )
            h_ra_pa, h_rb_pa, h_ra_pb = cur.fetchone()
            assert h_ra_pa != h_rb_pa, "fn_compute_audit_hash failed to cover reasoning!"
            assert h_ra_pa != h_ra_pb, "fn_compute_audit_hash failed to cover payload_json!"

            # 3) Verify bit-for-bit parity with TypeScript computeAuditHash()
            ts_script = (
                "import { computeAuditHash } from './src/lib/audit'; "
                f"console.log(computeAuditHash({{"
                f"prevHash: {'0'*64!r}, assemblyId: {asm_id!r}, taskId: 't1', actor: 'actor', "
                f"toolName: 'tool', resource: 'res', operation: 'op', verdict: 'allow', "
                f"policyName: 'pol', reasoning: 'reason A', payload: {payload_a}"
                "}));"
            )
            ts_res = subprocess.run(
                ["npx", "tsx", "-e", ts_script],
                cwd=str(CONSOLE_DIR),
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
            ts_hash = ts_res.stdout.strip().splitlines()[-1]
            assert ts_hash == h_ra_pa, f"TS/PLpgSQL hash mismatch: ts={ts_hash} pg={h_ra_pa}"

            # 4) Verify v_assembly_review_queue revision-scoped denials + assembly_block_count
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, version, backend, status, validation_passed, created_by)
                VALUES (%s::uuid, 1, 'opencascade', 'staged', TRUE, 'agent-a') RETURNING id::text
                """,
                (asm_id,),
            )
            rev_a = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, version, backend, status, validation_passed, created_by)
                VALUES (%s::uuid, 2, 'opencascade', 'staged', TRUE, 'agent-b') RETURNING id::text
                """,
                (asm_id,),
            )
            rev_b = cur.fetchone()[0]

            # Insert a block audit event ONLY on rev_a
            cur.execute(
                """
                INSERT INTO audit_events (
                    assembly_id, revision_id, task_id, actor, tool_name, resource, operation,
                    verdict, policy_name, reasoning, payload_json, prev_hash, entry_hash
                ) VALUES (
                    %s::uuid, %s::uuid, 't-a', 'agent-a', 'modify', 'res', 'write',
                    'block', 'ScopePolicy:rev_a_only', 'Blocked on rev_a', '{}'::jsonb, %s,
                    fn_compute_audit_hash(%s, %s::uuid, 't-a', 'agent-a', 'modify', 'res', 'write', 'block', 'ScopePolicy:rev_a_only', 'Blocked on rev_a', '{}'::jsonb)
                )
                """,
                (asm_id, rev_a, "0" * 64, "0" * 64, asm_id),
            )

            cur.execute(
                """
                SELECT revision_id::text, revision_auth_denial_count, latest_auth_denial_policy, assembly_block_count
                FROM v_assembly_review_queue
                WHERE assembly_id = %s::uuid
                """,
                (asm_id,),
            )
            q_rows = {r[0]: r[1:] for r in cur.fetchall()}
            assert q_rows[rev_a] == (1, "ScopePolicy:rev_a_only", 1), f"Unexpected rev_a queue row: {q_rows[rev_a]}"
            assert q_rows[rev_b] == (0, None, 1), (
                f"Denial from rev_a leaked onto rev_b in v_assembly_review_queue: {q_rows[rev_b]}"
            )
        conn.commit()
    print("  PASS: Canonical JSONB hash matches TS/PG bit-for-bit, blocks '|' injection, and review queue denials are revision-scoped.")


def wait_for_http(url: str, timeout_s: float = 35.0) -> None:
    deadline = time.time() + timeout_s
    last_err = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if 200 <= resp.status < 300:
                    return
        except Exception as exc:
            last_err = exc
        time.sleep(0.3)
    raise RuntimeError(f"Service at {url} did not become ready in {timeout_s}s: {last_err}")


def http_json(
    url: str,
    method: str = "GET",
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw)
        except Exception:
            return err.code, {"raw": raw}


def test_auth_fail_closed_and_least_privilege_session(test_url: str) -> None:
    print("[7/7] Testing P1-9 fail-closed prod auth & anonymous GET /api/auth/session -> engineer (403 on commit)...")

    # 1) Verify getAuthSecret() fails closed when NODE_ENV=production or DATUM_ENV=production without DATUM_AUTH_SECRET
    prod_env = os.environ.copy()
    prod_env["NODE_ENV"] = "production"
    prod_env["DATUM_ENV"] = "production"
    prod_env.pop("DATUM_AUTH_SECRET", None)
    prod_env.pop("AUTH_SECRET", None)
    prod_check = subprocess.run(
        [
            "npx",
            "tsx",
            "-e",
            "import { getAuthSecret } from './src/lib/auth'; try { getAuthSecret(); process.exit(2); } catch (e) { console.log('FAIL_CLOSED_OK:', e.message); }",
        ],
        cwd=str(CONSOLE_DIR),
        env=prod_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert prod_check.returncode == 0 and "FAIL_CLOSED_OK:" in prod_check.stdout, (
        f"Expected fail-closed throw in production without DATUM_AUTH_SECRET: rc={prod_check.returncode}, out={prod_check.stdout}, err={prod_check.stderr}"
    )

    # 2) Prepare a valid staged revision in test_url to exercise live HTTP endpoints
    with psycopg.connect(test_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO assemblies (slug, name, family, backend, current_version)
                VALUES ('auth-session-asm', 'Auth Session Assembly', 'test', 'opencascade', 1)
                RETURNING id::text
                """
            )
            asm_id = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, version, backend, status, validation_passed, created_by)
                VALUES (%s::uuid, 1, 'opencascade', 'committed', TRUE, 'seed')
                RETURNING id::text
                """,
                (asm_id,),
            )
            base_id = cur.fetchone()[0]
            cur.execute("UPDATE assemblies SET current_revision_id = %s::uuid WHERE id = %s::uuid", (base_id, asm_id))
            cur.execute(
                """
                INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
                VALUES (%s::uuid, %s::uuid, 2, 'opencascade', 'staged', TRUE, 'agent')
                RETURNING id::text
                """,
                (asm_id, base_id),
            )
            cand_id = cur.fetchone()[0]
        conn.commit()

    port = find_free_port()
    build_id = CONSOLE_DIR / ".next" / "BUILD_ID"
    session_src = CONSOLE_DIR / "src" / "app" / "api" / "auth" / "session" / "route.ts"
    use_prod_start = build_id.exists() and build_id.stat().st_mtime >= session_src.stat().st_mtime

    srv_env = os.environ.copy()
    srv_env["DATABASE_URL"] = test_url
    srv_env["DATUM_AUTH_SECRET"] = "test-suite-auth-secret"
    srv_env["DATUM_REVIEWER_KEY"] = "test-suite-reviewer-key"
    srv_env["CAD_RUNNER_URL"] = "http://127.0.0.1:1/api/v1/execute"
    srv_env["EXCHANGE_URL"] = "http://127.0.0.1:1"
    srv_env["PORT"] = str(port)

    cmd = (
        ["npx", "next", "start", "-p", str(port), "-H", "127.0.0.1"]
        if use_prod_start
        else ["npx", "next", "dev", "-p", str(port), "-H", "127.0.0.1"]
    )
    proc = subprocess.Popen(
        cmd,
        cwd=str(CONSOLE_DIR),
        env=srv_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        wait_for_http(f"{base}/api/health", timeout_s=45.0)

        # Anonymous GET /api/auth/session MUST default to 'engineer'
        st, sess = http_json(f"{base}/api/auth/session")
        assert st == 200, f"GET /api/auth/session returned {st}: {sess}"
        assert sess.get("role") == "engineer", f"Expected default role='engineer', got {sess}"
        eng_token = sess.get("token")
        assert eng_token, f"Expected signed session token, got {sess}"

        # Engineer attempting to commit MUST get 403 Forbidden
        st_commit, commit_body = http_json(
            f"{base}/api/revisions/{cand_id}/decision",
            method="POST",
            body={"decision": "approved", "expected_version": 1, "comment": "unauthorized"},
            headers={"Authorization": f"Bearer {eng_token}"},
        )
        assert st_commit == 403, f"Expected 403 on commit as default engineer, got {st_commit}: {commit_body}"

        # Elevating to reviewer WITHOUT elevation_key or with wrong key MUST fail with 403
        st_no_key, _ = http_json(
            f"{base}/api/auth/session",
            method="POST",
            body={"role": "reviewer"},
        )
        assert st_no_key == 403, f"Expected 403 elevating without elevation_key, got {st_no_key}"

        st_bad_key, _ = http_json(
            f"{base}/api/auth/session",
            method="POST",
            body={"role": "reviewer", "elevation_key": "wrong-key"},
        )
        assert st_bad_key == 403, f"Expected 403 elevating with wrong elevation_key, got {st_bad_key}"

        # Elevating WITH valid elevation_key succeeds -> reviewer can commit cleanly
        st_elev, elev_body = http_json(
            f"{base}/api/auth/session",
            method="POST",
            body={"role": "reviewer", "elevation_key": "test-suite-reviewer-key"},
        )
        assert st_elev == 200 and elev_body.get("role") == "reviewer", f"Reviewer elevation failed: {st_elev} {elev_body}"
        rev_token = elev_body["token"]

        st_ok, ok_body = http_json(
            f"{base}/api/revisions/{cand_id}/decision",
            method="POST",
            body={"decision": "approved", "expected_version": 1, "comment": "elevated commit"},
            headers={"Authorization": f"Bearer {rev_token}"},
        )
        assert st_ok == 200, f"Expected 200 on commit as elevated reviewer, got {st_ok}: {ok_body}"

        # Verify P0-6 in Console: POST /api/change-requests when CAD runner & Exchange are offline
        # returns 201 with honest runner_unavailable status and ZERO fabricated revisions/tokens.
        st_cr, cr_body = http_json(
            f"{base}/api/change-requests",
            method="POST",
            body={
                "assembly_id": asm_id,
                "title": "Offline Runner Honesty Test",
                "prompt": "Verify zero fabricated revision when CAD runner is unreachable.",
                "mode": "parallel_swarm",
                "agent_count": 4,
                "auto_execute": True,
            },
            headers={"Authorization": f"Bearer {eng_token}"},
        )
        assert st_cr == 201, f"Expected 201 from POST /api/change-requests, got {st_cr}: {cr_body}"
        exec_info = cr_body.get("execution") or {}
        assert exec_info.get("status") == "runner_unavailable", f"Expected runner_unavailable, got {exec_info}"
        assert exec_info.get("error") == "Live CAD runner is offline; change request saved as open.", (
            f"Unexpected runner_unavailable error: {exec_info}"
        )
        assert "revision_id" not in exec_info, f"Must not fabricate revision_id when offline: {exec_info}"
        cr_id = cr_body["change_request"]["id"]
        with psycopg.connect(test_url) as verify_conn:
            with verify_conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM revisions WHERE change_request_id = %s::uuid", (cr_id,))
                assert cur.fetchone()[0] == 0, "Fabricated revision found in DB for offline CR!"
                cur.execute(
                    "SELECT status, model_calls, token_usage FROM execution_runs WHERE change_request_id = %s::uuid",
                    (cr_id,),
                )
                run_row = cur.fetchone()
                assert run_row == ("runner_unavailable", 0, 0), f"Unexpected execution_runs row: {run_row}"
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    print("  PASS: Prod auth fails closed, anonymous session defaults to engineer (403 on commit), explicit key elevates to reviewer.")


def main() -> int:
    base_url = os.environ.get("DATABASE_URL", DEFAULT_ADMIN_URL)
    admin_url = replace_db_name(base_url, "postgres")
    test_url = replace_db_name(base_url, TEST_DB)

    try:
        test_concurrent_migrations(admin_url, test_url)
        test_interrupted_migration_recovery(admin_url, test_url)
        test_append_only_audit_trigger(test_url)
        test_concurrent_occ_commit(test_url)
        test_hardened_commit_and_restore_guards(test_url)
        test_canonical_audit_hash_and_revision_scoped_queue(test_url)
        test_auth_fail_closed_and_least_privilege_session(test_url)
        print("\nALL MIGRATION, TRANSACTION INTEGRITY, AUDIT, AND AUTH TESTS PASSED.")
        return 0
    finally:
        try:
            drop_test_db(admin_url, TEST_DB)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
