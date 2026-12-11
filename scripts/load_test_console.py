#!/usr/bin/env python3
"""
High-Scale Metadata API Load Test (100,000 Revisions + 1,000,000 Audit Events).

Seeds a PostgreSQL 17 database with:
  - 50 parametric CAD assemblies (with components, multi-hop dependencies & parameters)
  - 100,000 revision rows (including active staged/pending review queue items)
  - 100,000 validation_results rows
  - 1,000,000 append-only audit_events rows

Then executes concurrent HTTP requests against live Next.js Console & Go Exchange
metadata endpoints and verifies p95 <= 200 ms across every endpoint!
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import statistics
import subprocess
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg

REPO_ROOT = Path(__file__).resolve().parent.parent
CONSOLE_DIR = REPO_ROOT / "apps" / "console"
EXCHANGE_DIR = REPO_ROOT / "services" / "exchange"

DEFAULT_ADMIN_URL = "postgres://datum:datum_dev@localhost:55442/postgres?sslmode=disable"
BENCH_DB = "datum_loadtest"


def replace_db_name(url: str, new_db: str) -> str:
    parsed = urlparse(url)
    return urlunparse(parsed._replace(path=f"/{new_db}"))


def percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * (p / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)


def recreate_bench_db(admin_url: str, db_name: str) -> None:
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


def apply_migrations(db_url: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    res = subprocess.run(
        ["npx", "tsx", "src/db/migrate.ts"],
        cwd=str(CONSOLE_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Migration failed:\n{res.stdout}\n{res.stderr}")


def seed_high_scale(
    db_url: str,
    num_assemblies: int = 50,
    total_revisions: int = 100_000,
    total_audits: int = 1_000_000,
) -> dict[str, str]:
    """Bulk-loads 100k revisions, 100k validations, and 1M audit events using COPY."""
    t0 = time.perf_counter()
    now = datetime.now(timezone.utc)
    revs_per_asm = total_revisions // num_assemblies
    audits_per_asm = total_audits // num_assemblies

    assembly_ids = [str(uuid.uuid4()) for _ in range(num_assemblies)]
    sample_asm_id = assembly_ids[0]
    sample_staged_rev_id = ""
    sample_parent_rev_id = ""

    families = [
        "enclosure_housing",
        "thermal_manifold",
        "gear_train",
        "chassis_structural",
        "motor_enclosure",
    ]
    comp_keys = [
        "lower_tray",
        "cooling_plate",
        "cell_module_frame",
        "busbar_manifold",
        "shear_bulkhead",
        "top_lid_seal",
    ]
    actors = ["datum-agent-01", "datum-sw-agent", "swarm-worker-1", "swarm-worker-2", "a.vance@datum.eng"]
    policies = [
        "ScopePolicy:param_bounds_check",
        "ScopePolicy:protected_param_lock",
        "ScopePolicy:subgraph_partition_owner",
        "ValidationGate:interference_detected",
        "reviewer_approval_gate",
    ]
    verdicts = ["allow", "allow", "allow", "allow", "allow", "allow", "allow", "allow", "block", "escalate"]

    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            # 1. Assemblies + Components + Multi-hop Dependencies
            print(f"[seed] Inserting {num_assemblies} assemblies, {num_assemblies * len(comp_keys)} components & dependency chains...")
            asm_comp_ids: dict[str, list[str]] = {}
            for i, aid in enumerate(assembly_ids):
                fam = families[i % len(families)]
                backend = "solidworks" if i % 3 == 0 else "opencascade"
                cur.execute(
                    """
                    INSERT INTO assemblies (id, slug, name, family, backend, current_version, status)
                    VALUES (%s, %s, %s, %s, %s, %s, 'active')
                    """,
                    (aid, f"bench-asm-{i:03d}", f"Benchmark Assembly #{i:03d} ({fam})", fam, backend, revs_per_asm - 1),
                )
                cids = []
                for ck in comp_keys:
                    cid = str(uuid.uuid4())
                    cids.append(cid)
                    cur.execute(
                        """
                        INSERT INTO components (id, assembly_id, component_key, name, owner_group, material)
                        VALUES (%s, %s, %s, %s, 'structures', '6061-T6 Aluminum')
                        """,
                        (cid, aid, ck, f"{ck.replace('_', ' ').title()}"),
                    )
                asm_comp_ids[aid] = cids
                # Chain + cross-link dependencies (depth 5 with cycle)
                edges = [
                    (0, 1, "thermal_clearance", 1.5),
                    (1, 2, "flange_flush", 0.25),
                    (2, 3, "envelope_fit", 2.0),
                    (0, 4, "bolt_pattern_match", 0.0),
                    (4, 5, "bolt_pattern_match", 0.0),
                    (3, 5, "non_interference", 3.0),
                ]
                for s_idx, t_idx, kind, clr in edges:
                    cur.execute(
                        """
                        INSERT INTO component_dependencies (
                            assembly_id, source_component_id, target_component_id,
                            constraint_kind, params_json, min_clearance_mm, tolerance_mm
                        )
                        VALUES (%s, %s, %s, %s, '["param_a","param_b"]'::jsonb, %s, 0.05)
                        """,
                        (aid, cids[s_idx], cids[t_idx], kind, clr),
                    )
        conn.commit()

        # 2. Bulk COPY 100,000 revisions + 100,000 validation_results
        print(f"[seed] Bulk COPY {total_revisions:,} revisions & {total_revisions:,} validation_results...")
        t_rev = time.perf_counter()
        head_revs: list[tuple[str, str]] = []
        sample_staged_pairs: list[tuple[str, str, str]] = []  # (aid, parent_id, staged_id)

        with conn.cursor() as cur:
            # Generate revision rows per assembly
            all_rev_meta: list[tuple[str, str, bool]] = []  # (rev_id, aid, is_staged)
            with cur.copy(
                """
                COPY revisions (
                    id, assembly_id, parent_revision_id, version, backend, status,
                    volume_mm3, mass_kg, interference_count, validation_passed,
                    created_by, created_at, committed_at
                ) FROM STDIN
                """
            ) as copy:
                for a_idx, aid in enumerate(assembly_ids):
                    backend = "solidworks" if a_idx % 3 == 0 else "opencascade"
                    prev_rev_id = None
                    for v in range(1, revs_per_asm + 1):
                        rid = str(uuid.uuid4())
                        ts = now - timedelta(seconds=(revs_per_asm - v) * 60 + a_idx)
                        is_latest_staged = (v == revs_per_asm) and (a_idx < 25)
                        status = "staged" if is_latest_staged else "committed"
                        vol = 1_200_000.0 + v * 12.5
                        mass = 3.2 + v * 0.0001
                        clash = 1 if (is_latest_staged and a_idx % 5 == 0) else 0
                        passed = clash == 0
                        committed_at = None if is_latest_staged else ts
                        copy.write_row(
                            (
                                rid,
                                aid,
                                prev_rev_id,
                                v,
                                backend,
                                status,
                                vol,
                                mass,
                                clash,
                                passed,
                                "datum-agent",
                                ts,
                                committed_at,
                            )
                        )
                        all_rev_meta.append((rid, aid, is_latest_staged))
                        if v == revs_per_asm - 1:
                            head_revs.append((rid, aid))
                        if is_latest_staged and prev_rev_id is not None:
                            sample_staged_pairs.append((aid, prev_rev_id, rid))
                            if a_idx == 0:
                                sample_parent_rev_id = prev_rev_id
                                sample_staged_rev_id = rid
                        prev_rev_id = rid

            # Update assembly current_revision_id pointers
            for head_id, aid in head_revs:
                cur.execute("UPDATE assemblies SET current_revision_id = %s WHERE id = %s", (head_id, aid))

            # Insert realistic parameters for the sampled parent + staged revisions so v_parameter_diff_report is populated
            for aid, parent_id, staged_id in sample_staged_pairs:
                cids = asm_comp_ids[aid]
                for c_idx, cid in enumerate(cids):
                    for p_idx in range(3):
                        pname = f"dim_{p_idx}_mm"
                        base_v = 10.0 + c_idx * 5.0 + p_idx * 2.0
                        is_prot = p_idx == 2
                        cand_v = base_v if is_prot else base_v + (1.25 if p_idx == 0 else 0.0)
                        cur.execute(
                            """
                            INSERT INTO parameters (
                                assembly_id, component_id, revision_id, param_name, value, unit,
                                min_value, max_value, is_protected
                            ) VALUES (%s, %s, %s, %s, %s, 'mm', 1.0, 200.0, %s),
                                     (%s, %s, %s, %s, %s, 'mm', 1.0, 200.0, %s)
                            """,
                            (
                                aid, cid, parent_id, pname, base_v, is_prot,
                                aid, cid, staged_id, pname, cand_v, is_prot,
                            ),
                        )

            # Bulk COPY 100,000 validation_results
            with cur.copy(
                """
                COPY validation_results (
                    id, revision_id, check_name, category, passed, expected_val,
                    actual_val, tolerance, detail, created_at
                ) FROM STDIN
                """
            ) as copy:
                for idx, (rid, _aid, is_staged) in enumerate(all_rev_meta):
                    passed = not (is_staged and idx % 5 == 0)
                    copy.write_row(
                        (
                            str(uuid.uuid4()),
                            rid,
                            "pairwise_solid_interference",
                            "interference",
                            passed,
                            "0 pairs",
                            "0 pairs" if passed else "1 pair (0.35mm^3)",
                            0.001,
                            "Independent OCCT B-Rep check",
                            now,
                        )
                    )
        conn.commit()
        print(f"[seed] Loaded 100k revisions + 100k validations in {time.perf_counter() - t_rev:.2f}s")

        # 3. Bulk COPY 1,000,000 audit_events
        print(f"[seed] Bulk COPY {total_audits:,} audit_events...")
        t_aud = time.perf_counter()
        zero_hash = "0" * 64
        sample_hash = "a" * 64
        with conn.cursor() as cur:
            with cur.copy(
                """
                COPY audit_events (
                    id, seq, assembly_id, revision_id, task_id, actor, tool_name,
                    resource, operation, verdict, policy_name, reasoning,
                    payload_json, prev_hash, entry_hash, created_at
                ) FROM STDIN
                """
            ) as copy:
                seq = 0
                for a_idx, aid in enumerate(assembly_ids):
                    rev_for_asm = head_revs[a_idx][0]
                    for j in range(audits_per_asm):
                        seq += 1
                        actor = actors[(j + a_idx) % len(actors)]
                        policy = policies[j % len(policies)]
                        verdict = verdicts[j % len(verdicts)]
                        ts = now - timedelta(seconds=(audits_per_asm - j))
                        copy.write_row(
                            (
                                str(uuid.uuid4()),
                                seq,
                                aid,
                                rev_for_asm,
                                f"ECN-{a_idx:03d}-{j // 10}",
                                actor,
                                "cad.modify_parameter",
                                f"bench-asm-{a_idx:03d}/lower_tray.dim_0_mm",
                                "modify_parameter",
                                verdict,
                                policy,
                                "AgentGate policy evaluation",
                                "{}",
                                zero_hash if j == 0 else sample_hash,
                                sample_hash,
                                ts,
                            )
                        )
            cur.execute("SELECT setval('audit_events_seq_seq', (SELECT COALESCE(MAX(seq), 1) FROM audit_events))")
        conn.commit()
        print(f"[seed] Loaded 1,000,000 audit_events in {time.perf_counter() - t_aud:.2f}s")

    # Run VACUUM ANALYZE so visibility maps & statistics are fresh for index-only scans
    print("[seed] Running VACUUM ANALYZE...")
    t_vac = time.perf_counter()
    with psycopg.connect(db_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("VACUUM ANALYZE")
            cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM assemblies),
                    (SELECT COUNT(*) FROM revisions),
                    (SELECT COUNT(*) FROM validation_results),
                    (SELECT COUNT(*) FROM audit_events)
                """
            )
            counts = cur.fetchone()
    print(
        f"[seed] VACUUM ANALYZE done in {time.perf_counter() - t_vac:.2f}s "
        f"(total seed {time.perf_counter() - t0:.2f}s). Counts: "
        f"assemblies={counts[0]:,}, revisions={counts[1]:,}, validations={counts[2]:,}, audit_events={counts[3]:,}"
    )

    return {
        "assembly_id": sample_asm_id,
        "staged_revision_id": sample_staged_rev_id,
        "parent_revision_id": sample_parent_rev_id,
        "component_key": "lower_tray",
    }


def wait_for_http(url: str, timeout_s: float = 30.0) -> None:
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


def benchmark_endpoint(
    name: str,
    url: str,
    requests_count: int = 120,
    concurrency: int = 8,
) -> dict[str, float | int | str]:
    # Warmup
    for _ in range(5):
        with urllib.request.urlopen(url, timeout=10.0) as r:
            r.read()

    latencies_ms: list[float] = []
    errors = 0

    def one_call(_i: int) -> float:
        t0 = time.perf_counter()
        with urllib.request.urlopen(url, timeout=10.0) as r:
            body = r.read()
            if r.status != 200 or not body:
                raise RuntimeError(f"HTTP {r.status}")
        return (time.perf_counter() - t0) * 1000.0

    t_start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futs = [pool.submit(one_call, i) for i in range(requests_count)]
        for f in concurrent.futures.as_completed(futs):
            try:
                latencies_ms.append(f.result())
            except Exception:
                errors += 1
    total_s = time.perf_counter() - t_start

    latencies_ms.sort()
    p50 = percentile(latencies_ms, 50)
    p95 = percentile(latencies_ms, 95)
    p99 = percentile(latencies_ms, 99)
    mx = latencies_ms[-1] if latencies_ms else 0.0
    mean = statistics.mean(latencies_ms) if latencies_ms else 0.0

    return {
        "endpoint": name,
        "requests": len(latencies_ms),
        "errors": errors,
        "rps": round(len(latencies_ms) / max(total_s, 1e-6), 1),
        "p50_ms": round(p50, 2),
        "p95_ms": round(p95, 2),
        "p99_ms": round(p99, 2),
        "max_ms": round(mx, 2),
        "mean_ms": round(mean, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Datum 100k revisions / 1M audit events load test")
    parser.add_argument("--requests", type=int, default=120, help="Requests per endpoint")
    parser.add_argument("--concurrency", type=int, default=8, help="Concurrent HTTP workers")
    parser.add_argument("--keep-db", action="store_true", help="Keep datum_loadtest database after run")
    parser.add_argument("--console-port", type=int, default=3019, help="Temporary Next.js benchmark port")
    parser.add_argument("--exchange-port", type=int, default=8099, help="Temporary Go Exchange benchmark port")
    parser.add_argument("--grpc-port", type=int, default=50069, help="Temporary Go gRPC benchmark port")
    args = parser.parse_args()

    base_url = os.environ.get("DATABASE_URL", DEFAULT_ADMIN_URL)
    admin_url = replace_db_name(base_url, "postgres")
    bench_url = replace_db_name(base_url, BENCH_DB)

    console_proc: subprocess.Popen[str] | None = None
    exchange_proc: subprocess.Popen[str] | None = None

    try:
        print(f"[setup] Creating fresh benchmark database '{BENCH_DB}' on PostgreSQL 17...")
        recreate_bench_db(admin_url, BENCH_DB)
        apply_migrations(bench_url)

        targets = seed_high_scale(
            bench_url,
            num_assemblies=50,
            total_revisions=100_000,
            total_audits=1_000_000,
        )

        # Build Go Exchange binary and start both Go Exchange + Next.js production server against datum_loadtest
        print("[setup] Building Go Exchange binary & launching servers against 100k/1M dataset...")
        exch_bin = EXCHANGE_DIR / "bin" / "exchange"
        exch_bin.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["go", "build", "-o", str(exch_bin), "./cmd/exchange"],
            cwd=str(EXCHANGE_DIR),
            check=True,
        )

        exch_env = os.environ.copy()
        exch_env["DATABASE_URL"] = bench_url
        exch_env["EXCHANGE_HTTP_ADDR"] = f":{args.exchange_port}"
        exch_env["EXCHANGE_GRPC_ADDR"] = f":{args.grpc_port}"
        exch_env.setdefault("DATUM_AUTH_SECRET", "datum-loadtest-hmac-secret")
        exchange_proc = subprocess.Popen(
            [str(exch_bin)],
            cwd=str(EXCHANGE_DIR),
            env=exch_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        console_env = os.environ.copy()
        console_env["DATABASE_URL"] = bench_url
        console_env["EXCHANGE_URL"] = f"http://127.0.0.1:{args.exchange_port}"
        console_env["NEXT_PUBLIC_EXCHANGE_URL"] = f"http://127.0.0.1:{args.exchange_port}"
        console_env["PORT"] = str(args.console_port)
        console_env.setdefault("DATUM_AUTH_SECRET", "datum-loadtest-hmac-secret")
        console_env.setdefault("DATUM_REVIEWER_KEY", "datum-loadtest-reviewer-key")
        console_proc = subprocess.Popen(
            ["npx", "next", "start", "-p", str(args.console_port), "-H", "127.0.0.1"],
            cwd=str(CONSOLE_DIR),
            env=console_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        wait_for_http(f"http://127.0.0.1:{args.exchange_port}/health")
        wait_for_http(f"http://127.0.0.1:{args.console_port}/api/health")
        print("[setup] Both Next.js Console & Go Exchange are LIVE against 100k revisions + 1M audit events.\n")

        c_base = f"http://127.0.0.1:{args.console_port}"
        e_base = f"http://127.0.0.1:{args.exchange_port}"
        aid = targets["assembly_id"]
        rid = targets["staged_revision_id"]
        ckey = targets["component_key"]

        endpoints = [
            ("Next GET /api/review-queue (v_assembly_review_queue)", f"{c_base}/api/review-queue?limit=50"),
            ("Next GET /api/assemblies/[id] (v_revision_lineage_summary)", f"{c_base}/api/assemblies/{aid}?limit=25"),
            ("Next GET /api/revisions/[id]/diff (v_parameter_diff_report)", f"{c_base}/api/revisions/{rid}/diff"),
            ("Next GET /api/revisions/[id]/audit (v_authorization_audit_summary + 1M)", f"{c_base}/api/revisions/{rid}/audit?limit=50"),
            ("Next GET /api/assemblies/[id]/impact (fn_component_impact_tree)", f"{c_base}/api/assemblies/{aid}/impact?componentKey={ckey}"),
            ("Go   GET /api/v1/assemblies", f"{e_base}/api/v1/assemblies?limit=50"),
            ("Go   GET /api/v1/impact/[asm]/[comp] (fn_component_impact_tree)", f"{e_base}/api/v1/impact/{aid}/{ckey}"),
        ]

        results = []
        all_pass = True
        print(f"{'Endpoint':<72} {'p50':>7} {'p95':>7} {'p99':>7} {'max':>7} {'RPS':>7} {'Err':>4}")
        print("-" * 117)
        for name, url in endpoints:
            m = benchmark_endpoint(name, url, requests_count=args.requests, concurrency=args.concurrency)
            results.append(m)
            status_ok = m["errors"] == 0 and float(m["p95_ms"]) <= 200.0
            if not status_ok:
                all_pass = False
            print(
                f"{name:<72} {m['p50_ms']:>6.1f}ms {m['p95_ms']:>6.1f}ms {m['p99_ms']:>6.1f}ms "
                f"{m['max_ms']:>6.1f}ms {m['rps']:>7.1f} {m['errors']:>4}"
            )

        print("\nJSON_SUMMARY=" + json.dumps({"all_pass": all_pass, "results": results}))
        if not all_pass:
            print("\nFAIL: One or more endpoints exceeded p95 <= 200 ms SLA or returned errors!")
            return 1

        print("\nPASS: ALL metadata endpoints achieved p95 <= 200 ms at 100,000 revisions + 1,000,000 audit events!")
        return 0
    finally:
        for p in (console_proc, exchange_proc):
            if p is not None and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
        if not args.keep_db:
            try:
                with psycopg.connect(admin_url, autocommit=True) as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT pg_terminate_backend(pid)
                            FROM pg_stat_activity
                            WHERE datname = %s AND pid <> pg_backend_pid()
                            """,
                            (BENCH_DB,),
                        )
                        cur.execute(f'DROP DATABASE IF EXISTS "{BENCH_DB}"')
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
