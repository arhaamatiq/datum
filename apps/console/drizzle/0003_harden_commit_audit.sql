-- Datum Engineering Console & Exchange Service
-- Migration 0003: Principal Hardening
--   * P0-7:  Lineage + geometric validation guards on fn_commit_revision_atomic;
--            strict committed/superseded target guard on fn_restore_revision_atomic.
--   * P1-10: Canonical JSONB SHA-256 fn_compute_audit_hash covering reasoning +
--            payload_json and immune to '|' delimiter injection.
--   * P1-11: Revision-scoped latest_auth_denial_* in v_assembly_review_queue
--            plus explicit assembly_block_count and supporting partial index.

-- Supporting partial index for O(log N) revision-scoped latest denial lookup
CREATE INDEX IF NOT EXISTS idx_audit_events_revision_block_created
    ON audit_events (revision_id, created_at DESC) WHERE verdict = 'block';

-- ============================================================================
-- HELPER FUNCTION: fn_compute_audit_hash (P1-10)
-- Drops legacy 9-arg pipe-concatenated overload and replaces it with an 11-arg
-- signature whose optional p_reasoning / p_payload defaults keep existing
-- 9-arg SQL callers compatible while hashing canonical JSONB via SHA-256.
-- ============================================================================
DROP FUNCTION IF EXISTS fn_compute_audit_hash(
    TEXT, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT
);

CREATE OR REPLACE FUNCTION fn_compute_audit_hash(
    p_prev_hash   TEXT,
    p_assembly_id UUID,
    p_task_id     TEXT,
    p_actor       TEXT,
    p_tool_name   TEXT,
    p_resource    TEXT,
    p_operation   TEXT,
    p_verdict     TEXT,
    p_policy_name TEXT,
    p_reasoning   TEXT  DEFAULT '',
    p_payload     JSONB DEFAULT '{}'::jsonb
)
RETURNS TEXT
LANGUAGE sql
IMMUTABLE
AS $$
    SELECT encode(
        digest(
            jsonb_build_object(
                'prev_hash',   COALESCE(p_prev_hash, ''),
                'assembly_id', COALESCE(p_assembly_id::TEXT, ''),
                'task_id',     COALESCE(p_task_id, ''),
                'actor',       COALESCE(p_actor, ''),
                'tool_name',   COALESCE(p_tool_name, ''),
                'resource',    COALESCE(p_resource, ''),
                'operation',   COALESCE(p_operation, ''),
                'verdict',     COALESCE(p_verdict, ''),
                'policy_name', COALESCE(p_policy_name, ''),
                'reasoning',   COALESCE(p_reasoning, ''),
                'payload',     COALESCE(p_payload, '{}'::jsonb)
            )::TEXT,
            'sha256'
        ),
        'hex'
    );
$$;


-- ============================================================================
-- VIEW 1: v_assembly_review_queue (P1-11)
-- Scopes latest_auth_denial_* strictly to ae.revision_id = r.id so denials
-- from unrelated change requests never bleed across candidate rows, while
-- exposing assembly_block_count clearly as an assembly-level total.
-- ============================================================================
CREATE OR REPLACE VIEW v_assembly_review_queue AS
SELECT
    r.id                              AS revision_id,
    a.id                              AS assembly_id,
    a.slug                            AS assembly_slug,
    a.name                            AS assembly_name,
    a.family                          AS assembly_family,
    a.backend                         AS assembly_backend,
    a.current_version                 AS assembly_current_version,
    a.current_revision_id             AS assembly_current_revision_id,
    r.parent_revision_id,
    r.version                         AS revision_version,
    r.backend                         AS revision_backend,
    r.status                          AS revision_status,
    r.volume_mm3,
    r.mass_kg,
    r.interference_count,
    r.validation_passed,
    r.created_by,
    r.created_at                      AS revision_created_at,
    cr.id                             AS change_request_id,
    cr.title                          AS change_request_title,
    cr.requester                      AS change_request_requester,
    cr.status                         AS change_request_status,
    cr.base_version                   AS change_request_base_version,
    COALESCE(vs.failed_checks, 0)     AS failed_validation_count,
    COALESCE(vs.total_checks, 0)      AS total_validation_count,
    COALESCE(rd.revision_denials, 0)  AS revision_auth_denial_count,
    ld.created_at                     AS latest_auth_denial_at,
    ld.policy_name                    AS latest_auth_denial_policy,
    ld.reasoning                      AS latest_auth_denial_reason,
    ld.actor                          AS latest_auth_denial_actor,
    COALESCE(ab.assembly_blocks, 0)   AS assembly_block_count
FROM revisions r
JOIN assemblies a
    ON a.id = r.assembly_id
LEFT JOIN change_requests cr
    ON cr.id = r.change_request_id
LEFT JOIN LATERAL (
    SELECT
        COUNT(*) FILTER (WHERE vr.passed = FALSE)::INT AS failed_checks,
        COUNT(*)::INT                                  AS total_checks
    FROM validation_results vr
    WHERE vr.revision_id = r.id
) vs ON TRUE
LEFT JOIN LATERAL (
    SELECT COUNT(*)::INT AS revision_denials
    FROM audit_events ae
    WHERE ae.revision_id = r.id
      AND ae.verdict = 'block'
) rd ON TRUE
LEFT JOIN LATERAL (
    SELECT ae.created_at, ae.policy_name, ae.reasoning, ae.actor
    FROM audit_events ae
    WHERE ae.revision_id = r.id
      AND ae.verdict = 'block'
    ORDER BY ae.created_at DESC
    LIMIT 1
) ld ON TRUE
LEFT JOIN LATERAL (
    SELECT COUNT(*)::INT AS assembly_blocks
    FROM audit_events ae
    WHERE ae.assembly_id = r.assembly_id
      AND ae.verdict = 'block'
) ab ON TRUE
WHERE r.status IN ('staged', 'pending_review', 'rework_requested');


-- ============================================================================
-- FUNCTION 2: fn_commit_revision_atomic (P0-7 + P1-10)
-- Enforces:
--   1. Row-level FOR UPDATE lock + optimistic concurrency expected_version (40001)
--   2. Strict parent lineage check against assemblies.current_revision_id (40001)
--   3. Independent geometric validation gate (validation_passed IS TRUE) (22023)
--   4. Canonical JSONB hash-chained audit entry covering reasoning & payload_json
-- ============================================================================
CREATE OR REPLACE FUNCTION fn_commit_revision_atomic(
    p_revision_id      UUID,
    p_expected_version INTEGER,
    p_reviewer         TEXT,
    p_comment          TEXT DEFAULT ''
)
RETURNS TABLE (
    revision_id    UUID,
    assembly_id    UUID,
    new_version    INTEGER,
    decision_id    UUID,
    audit_event_id UUID,
    outbox_id      BIGINT,
    committed_at   TIMESTAMPTZ
)
LANGUAGE plpgsql
AS $$
DECLARE
    v_rev          revisions%ROWTYPE;
    v_asm          assemblies%ROWTYPE;
    v_new_version  INTEGER;
    v_now          TIMESTAMPTZ := NOW();
    v_decision_id  UUID;
    v_audit_id     UUID;
    v_outbox_id    BIGINT;
    v_prev_hash    TEXT;
    v_entry_hash   TEXT;
    v_task_id      TEXT;
    v_resource     TEXT;
    v_reasoning    TEXT;
    v_payload      JSONB;
BEGIN
    -- Locate revision first
    SELECT * INTO v_rev
    FROM revisions r
    WHERE r.id = p_revision_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'revision % not found', p_revision_id
            USING ERRCODE = 'P0002';
    END IF;

    -- Row-level lock on parent assembly for atomic OCC check & head pointer swap
    SELECT * INTO v_asm
    FROM assemblies a
    WHERE a.id = v_rev.assembly_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'assembly % not found', v_rev.assembly_id
            USING ERRCODE = 'P0002';
    END IF;

    -- Optimistic concurrency guard
    IF v_asm.current_version <> p_expected_version THEN
        RAISE EXCEPTION 'optimistic concurrency conflict on assembly %: expected version %, actual version %',
            v_asm.slug, p_expected_version, v_asm.current_version
            USING ERRCODE = '40001';
    END IF;

    -- Re-fetch revision under lock to verify state, lineage, and geometric validation
    SELECT * INTO v_rev
    FROM revisions r
    WHERE r.id = p_revision_id
    FOR UPDATE;

    IF v_rev.status = 'committed' THEN
        RAISE EXCEPTION 'revision % is already committed', p_revision_id
            USING ERRCODE = '22023';
    END IF;

    IF v_rev.status = 'rejected' THEN
        RAISE EXCEPTION 'revision % was rejected and cannot be committed', p_revision_id
            USING ERRCODE = '22023';
    END IF;

    IF v_rev.status = 'failed' THEN
        RAISE EXCEPTION 'revision % failed execution and cannot be committed', p_revision_id
            USING ERRCODE = '22023';
    END IF;

    -- Enforce revision lineage against locked assembly head (prevents committing stale geometry)
    IF v_rev.parent_revision_id IS DISTINCT FROM v_asm.current_revision_id THEN
        RAISE EXCEPTION 'stale revision lineage: revision parent % does not match current head %',
            v_rev.parent_revision_id, v_asm.current_revision_id
            USING ERRCODE = '40001';
    END IF;

    -- Enforce independent geometric validation gate
    IF v_rev.validation_passed IS NOT TRUE THEN
        RAISE EXCEPTION 'cannot commit revision %: independent geometric validation has not passed',
            p_revision_id
            USING ERRCODE = '22023';
    END IF;

    v_new_version := v_asm.current_version + 1;

    -- Update revision state
    UPDATE revisions
    SET status = 'committed',
        version = v_new_version,
        committed_at = v_now
    WHERE id = p_revision_id;

    -- Advance assembly head pointer & version
    UPDATE assemblies
    SET current_revision_id = p_revision_id,
        current_version = v_new_version,
        updated_at = v_now
    WHERE id = v_asm.id;

    -- Update linked change request if present
    IF v_rev.change_request_id IS NOT NULL THEN
        UPDATE change_requests
        SET status = 'committed'
        WHERE id = v_rev.change_request_id;
    END IF;

    -- Record review decision
    INSERT INTO review_decisions (
        revision_id,
        change_request_id,
        reviewer,
        decision,
        comment,
        created_at
    )
    VALUES (
        p_revision_id,
        v_rev.change_request_id,
        p_reviewer,
        'approved',
        COALESCE(p_comment, ''),
        v_now
    )
    RETURNING id INTO v_decision_id;

    -- Compute canonical JSONB hash-chained audit entry (assembly row is locked)
    SELECT ae.entry_hash INTO v_prev_hash
    FROM audit_events ae
    WHERE ae.assembly_id = v_asm.id
    ORDER BY ae.seq DESC
    LIMIT 1;

    IF v_prev_hash IS NULL THEN
        v_prev_hash := repeat('0', 64);
    END IF;

    v_task_id := COALESCE(v_rev.change_request_id::TEXT, 'manual-review-' || p_revision_id::TEXT);
    v_resource := v_asm.slug || '@' || p_revision_id::TEXT;
    v_reasoning := CASE
        WHEN COALESCE(p_comment, '') <> '' THEN 'Reviewer approved and committed revision: ' || p_comment
        ELSE 'Reviewer approved and atomically committed revision v' || v_new_version
    END;
    v_payload := jsonb_build_object(
        'expected_version', p_expected_version,
        'new_version', v_new_version,
        'decision_id', v_decision_id,
        'previous_revision_id', v_asm.current_revision_id
    );

    v_entry_hash := fn_compute_audit_hash(
        v_prev_hash,
        v_asm.id,
        v_task_id,
        p_reviewer,
        'commit_revision_atomic',
        v_resource,
        'commit',
        'allow',
        'reviewer_approval_gate',
        v_reasoning,
        v_payload
    );

    INSERT INTO audit_events (
        assembly_id,
        revision_id,
        task_id,
        actor,
        tool_name,
        resource,
        operation,
        verdict,
        policy_name,
        reasoning,
        payload_json,
        prev_hash,
        entry_hash,
        created_at
    )
    VALUES (
        v_asm.id,
        p_revision_id,
        v_task_id,
        p_reviewer,
        'commit_revision_atomic',
        v_resource,
        'commit',
        'allow',
        'reviewer_approval_gate',
        v_reasoning,
        v_payload,
        v_prev_hash,
        v_entry_hash,
        v_now
    )
    RETURNING id INTO v_audit_id;

    -- Write transactional outbox event for real-time SSE streaming
    INSERT INTO outbox_events (
        event_type,
        aggregate_id,
        payload_json,
        created_at
    )
    VALUES (
        'revision.committed',
        v_asm.id,
        jsonb_build_object(
            'assembly_id', v_asm.id,
            'assembly_slug', v_asm.slug,
            'revision_id', p_revision_id,
            'previous_revision_id', v_asm.current_revision_id,
            'new_version', v_new_version,
            'reviewer', p_reviewer,
            'comment', COALESCE(p_comment, ''),
            'decision_id', v_decision_id,
            'audit_event_id', v_audit_id,
            'committed_at', v_now
        ),
        v_now
    )
    RETURNING id INTO v_outbox_id;

    RETURN QUERY
    SELECT
        p_revision_id,
        v_asm.id,
        v_new_version,
        v_decision_id,
        v_audit_id,
        v_outbox_id,
        v_now;
END;
$$;


-- ============================================================================
-- FUNCTION 3: fn_restore_revision_atomic (P0-7 + P1-10)
-- Restricts restore targets strictly to previously committed/superseded
-- revisions (never rejected, failed, or uncommitted candidates) and computes
-- canonical JSONB hash-chained audit entries covering reasoning & payload_json.
-- ============================================================================
CREATE OR REPLACE FUNCTION fn_restore_revision_atomic(
    p_assembly_id        UUID,
    p_target_revision_id UUID,
    p_reviewer           TEXT,
    p_comment            TEXT DEFAULT ''
)
RETURNS TABLE (
    assembly_id          UUID,
    restored_revision_id UUID,
    previous_revision_id UUID,
    new_version          INTEGER,
    decision_id          UUID,
    audit_event_id       UUID,
    outbox_id            BIGINT
)
LANGUAGE plpgsql
AS $$
DECLARE
    v_asm          assemblies%ROWTYPE;
    v_target       revisions%ROWTYPE;
    v_new_version  INTEGER;
    v_now          TIMESTAMPTZ := NOW();
    v_decision_id  UUID;
    v_audit_id     UUID;
    v_outbox_id    BIGINT;
    v_prev_hash    TEXT;
    v_entry_hash   TEXT;
    v_task_id      TEXT;
    v_resource     TEXT;
    v_reasoning    TEXT;
    v_payload      JSONB;
BEGIN
    -- Lock assembly row
    SELECT * INTO v_asm
    FROM assemblies a
    WHERE a.id = p_assembly_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'assembly % not found', p_assembly_id
            USING ERRCODE = 'P0002';
    END IF;

    -- Verify target revision belongs to this assembly and lock row
    SELECT * INTO v_target
    FROM revisions r
    WHERE r.id = p_target_revision_id
      AND r.assembly_id = p_assembly_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'target revision % does not belong to assembly %', p_target_revision_id, p_assembly_id
            USING ERRCODE = 'P0002';
    END IF;

    -- Strictly forbid restoring rejected, failed, or never-committed revisions
    IF v_target.status NOT IN ('committed', 'superseded') THEN
        RAISE EXCEPTION 'cannot restore revision % with status %', p_target_revision_id, v_target.status
            USING ERRCODE = '22023';
    END IF;

    v_new_version := v_asm.current_version + 1;

    -- Point head back to target revision and advance monotonic assembly version
    UPDATE assemblies
    SET current_revision_id = p_target_revision_id,
        current_version = v_new_version,
        updated_at = v_now
    WHERE id = p_assembly_id;

    -- Only flip superseded targets back to committed (never rejected or failed)
    IF v_target.status = 'superseded' THEN
        UPDATE revisions
        SET status = 'committed',
            committed_at = COALESCE(committed_at, v_now)
        WHERE id = p_target_revision_id;
    END IF;

    -- Record restoration review decision
    INSERT INTO review_decisions (
        revision_id,
        change_request_id,
        reviewer,
        decision,
        comment,
        created_at
    )
    VALUES (
        p_target_revision_id,
        v_target.change_request_id,
        p_reviewer,
        'restored',
        COALESCE(NULLIF(p_comment, ''), 'Restored assembly head to revision v' || v_target.version),
        v_now
    )
    RETURNING id INTO v_decision_id;

    -- Append canonical JSONB hash-chained audit entry
    SELECT ae.entry_hash INTO v_prev_hash
    FROM audit_events ae
    WHERE ae.assembly_id = p_assembly_id
    ORDER BY ae.seq DESC
    LIMIT 1;

    IF v_prev_hash IS NULL THEN
        v_prev_hash := repeat('0', 64);
    END IF;

    v_task_id := 'restore-' || p_target_revision_id::TEXT;
    v_resource := v_asm.slug || '@' || p_target_revision_id::TEXT;
    v_reasoning := COALESCE(NULLIF(p_comment, ''), 'Atomic rollback to revision ' || p_target_revision_id::TEXT);
    v_payload := jsonb_build_object(
        'previous_revision_id', v_asm.current_revision_id,
        'restored_revision_id', p_target_revision_id,
        'new_version', v_new_version,
        'decision_id', v_decision_id
    );

    v_entry_hash := fn_compute_audit_hash(
        v_prev_hash,
        p_assembly_id,
        v_task_id,
        p_reviewer,
        'restore_revision_atomic',
        v_resource,
        'restore',
        'allow',
        'reviewer_rollback_gate',
        v_reasoning,
        v_payload
    );

    INSERT INTO audit_events (
        assembly_id,
        revision_id,
        task_id,
        actor,
        tool_name,
        resource,
        operation,
        verdict,
        policy_name,
        reasoning,
        payload_json,
        prev_hash,
        entry_hash,
        created_at
    )
    VALUES (
        p_assembly_id,
        p_target_revision_id,
        v_task_id,
        p_reviewer,
        'restore_revision_atomic',
        v_resource,
        'restore',
        'allow',
        'reviewer_rollback_gate',
        v_reasoning,
        v_payload,
        v_prev_hash,
        v_entry_hash,
        v_now
    )
    RETURNING id INTO v_audit_id;

    -- Emit transactional outbox event
    INSERT INTO outbox_events (
        event_type,
        aggregate_id,
        payload_json,
        created_at
    )
    VALUES (
        'revision.restored',
        p_assembly_id,
        jsonb_build_object(
            'assembly_id', p_assembly_id,
            'assembly_slug', v_asm.slug,
            'restored_revision_id', p_target_revision_id,
            'previous_revision_id', v_asm.current_revision_id,
            'new_version', v_new_version,
            'reviewer', p_reviewer,
            'comment', COALESCE(p_comment, ''),
            'audit_event_id', v_audit_id
        ),
        v_now
    )
    RETURNING id INTO v_outbox_id;

    RETURN QUERY
    SELECT
        p_assembly_id,
        p_target_revision_id,
        v_asm.current_revision_id,
        v_new_version,
        v_decision_id,
        v_audit_id,
        v_outbox_id;
END;
$$;
