-- Datum Engineering Console & Exchange Service
-- Migration 0001: Core 10 Domain Tables + Transactional Outbox + Strategic Indexes

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. assemblies
CREATE TABLE IF NOT EXISTS assemblies (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug                TEXT NOT NULL UNIQUE,
    name                TEXT NOT NULL,
    family              TEXT NOT NULL,
    backend             TEXT NOT NULL DEFAULT 'opencascade',
    source_path         TEXT,
    current_revision_id UUID,
    current_version     INTEGER NOT NULL DEFAULT 1,
    status              TEXT NOT NULL DEFAULT 'active',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_assemblies_family ON assemblies (family);
CREATE INDEX IF NOT EXISTS idx_assemblies_status ON assemblies (status);

-- 2. components
CREATE TABLE IF NOT EXISTS components (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assembly_id   UUID NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    component_key TEXT NOT NULL,
    name          TEXT NOT NULL,
    owner_group   TEXT NOT NULL DEFAULT 'mechanical',
    material      TEXT NOT NULL DEFAULT '6061-T6 Aluminum',
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uq_components_assembly_key UNIQUE (assembly_id, component_key)
);

CREATE INDEX IF NOT EXISTS idx_components_assembly ON components (assembly_id);

-- 3. component_dependencies
CREATE TABLE IF NOT EXISTS component_dependencies (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assembly_id         UUID NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    source_component_id UUID NOT NULL REFERENCES components(id) ON DELETE CASCADE,
    target_component_id UUID NOT NULL REFERENCES components(id) ON DELETE CASCADE,
    constraint_kind     TEXT NOT NULL,
    params_json         JSONB NOT NULL DEFAULT '[]'::jsonb,
    min_clearance_mm    DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    tolerance_mm        DOUBLE PRECISION NOT NULL DEFAULT 0.05
);

CREATE INDEX IF NOT EXISTS idx_comp_deps_assembly_src
    ON component_dependencies (assembly_id, source_component_id);
CREATE INDEX IF NOT EXISTS idx_comp_deps_assembly_tgt
    ON component_dependencies (assembly_id, target_component_id);
CREATE INDEX IF NOT EXISTS idx_comp_deps_params_gin
    ON component_dependencies USING GIN (params_json);

-- 5. change_requests
CREATE TABLE IF NOT EXISTS change_requests (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assembly_id             UUID NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    title                   TEXT NOT NULL,
    prompt                  TEXT NOT NULL,
    requester               TEXT NOT NULL,
    status                  TEXT NOT NULL DEFAULT 'open',
    allowed_components_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    allowed_params_json     JSONB NOT NULL DEFAULT '[]'::jsonb,
    base_revision_id        UUID,
    base_version            INTEGER NOT NULL DEFAULT 1,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_change_requests_assembly_created
    ON change_requests (assembly_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_change_requests_status
    ON change_requests (status);
CREATE INDEX IF NOT EXISTS idx_change_requests_allowed_comps_gin
    ON change_requests USING GIN (allowed_components_json);
CREATE INDEX IF NOT EXISTS idx_change_requests_allowed_params_gin
    ON change_requests USING GIN (allowed_params_json);

-- 6. revisions
CREATE TABLE IF NOT EXISTS revisions (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assembly_id        UUID NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    parent_revision_id UUID REFERENCES revisions(id) ON DELETE SET NULL,
    change_request_id  UUID REFERENCES change_requests(id) ON DELETE SET NULL,
    version            INTEGER NOT NULL DEFAULT 1,
    backend            TEXT NOT NULL DEFAULT 'opencascade',
    status             TEXT NOT NULL DEFAULT 'staged',
    volume_mm3         DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    mass_kg            DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    interference_count INTEGER NOT NULL DEFAULT 0,
    validation_passed  BOOLEAN NOT NULL DEFAULT FALSE,
    step_path          TEXT,
    stl_path           TEXT,
    diff_json          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by         TEXT NOT NULL DEFAULT 'datum-agent',
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    committed_at       TIMESTAMPTZ
);

-- Deferred FKs linking assemblies.current_revision_id and change_requests.base_revision_id
ALTER TABLE assemblies
    DROP CONSTRAINT IF EXISTS fk_assemblies_current_revision;
ALTER TABLE assemblies
    ADD CONSTRAINT fk_assemblies_current_revision
    FOREIGN KEY (current_revision_id) REFERENCES revisions(id)
    ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE change_requests
    DROP CONSTRAINT IF EXISTS fk_change_requests_base_revision;
ALTER TABLE change_requests
    ADD CONSTRAINT fk_change_requests_base_revision
    FOREIGN KEY (base_revision_id) REFERENCES revisions(id)
    ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;

-- High-selectivity B-Tree & partial indexes for 100k+ revision scale
CREATE INDEX IF NOT EXISTS idx_revisions_assembly_created
    ON revisions (assembly_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_revisions_status_created
    ON revisions (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_revisions_review_queue_active
    ON revisions (created_at DESC, id)
    WHERE status IN ('staged', 'pending_review', 'rework_requested');
CREATE INDEX IF NOT EXISTS idx_revisions_change_request
    ON revisions (change_request_id);
CREATE INDEX IF NOT EXISTS idx_revisions_parent
    ON revisions (parent_revision_id);
CREATE INDEX IF NOT EXISTS idx_revisions_diff_gin
    ON revisions USING GIN (diff_json);

-- 4. parameters
CREATE TABLE IF NOT EXISTS parameters (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assembly_id     UUID NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    component_id    UUID NOT NULL REFERENCES components(id) ON DELETE CASCADE,
    revision_id     UUID NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
    param_name      TEXT NOT NULL,
    value           DOUBLE PRECISION NOT NULL,
    unit            TEXT NOT NULL DEFAULT 'mm',
    min_value       DOUBLE PRECISION NOT NULL,
    max_value       DOUBLE PRECISION NOT NULL,
    is_protected    BOOLEAN NOT NULL DEFAULT FALSE,
    native_dim_name TEXT,
    CONSTRAINT uq_parameters_rev_comp_name UNIQUE (revision_id, component_id, param_name)
);

CREATE INDEX IF NOT EXISTS idx_parameters_assembly_rev
    ON parameters (assembly_id, revision_id);
CREATE INDEX IF NOT EXISTS idx_parameters_rev_protected
    ON parameters (revision_id) WHERE is_protected = TRUE;

-- 7. execution_runs
CREATE TABLE IF NOT EXISTS execution_runs (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    change_request_id UUID NOT NULL REFERENCES change_requests(id) ON DELETE CASCADE,
    revision_id       UUID REFERENCES revisions(id) ON DELETE SET NULL,
    mode              TEXT NOT NULL DEFAULT 'single_agent',
    agent_count       INTEGER NOT NULL DEFAULT 1,
    status            TEXT NOT NULL DEFAULT 'running',
    wall_clock_ms     INTEGER NOT NULL DEFAULT 0,
    model_calls       INTEGER NOT NULL DEFAULT 0,
    token_usage       INTEGER NOT NULL DEFAULT 0,
    error_message     TEXT,
    started_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at       TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_execution_runs_cr
    ON execution_runs (change_request_id);
CREATE INDEX IF NOT EXISTS idx_execution_runs_rev
    ON execution_runs (revision_id);

-- 8. validation_results
CREATE TABLE IF NOT EXISTS validation_results (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    revision_id  UUID NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
    check_name   TEXT NOT NULL,
    category     TEXT NOT NULL,
    passed       BOOLEAN NOT NULL,
    expected_val TEXT NOT NULL,
    actual_val   TEXT NOT NULL,
    tolerance    DOUBLE PRECISION,
    detail       TEXT NOT NULL DEFAULT '',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_validation_results_rev_cat
    ON validation_results (revision_id, category);
CREATE INDEX IF NOT EXISTS idx_validation_results_rev_passed
    ON validation_results (revision_id, passed);
CREATE INDEX IF NOT EXISTS idx_validation_results_rev_failed
    ON validation_results (revision_id) WHERE passed = FALSE;

-- 9. audit_events (append-only hash-chained ledger)
CREATE SEQUENCE IF NOT EXISTS audit_events_seq_seq;

CREATE TABLE IF NOT EXISTS audit_events (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    seq          BIGINT NOT NULL DEFAULT nextval('audit_events_seq_seq') UNIQUE,
    assembly_id  UUID NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
    revision_id  UUID REFERENCES revisions(id) ON DELETE SET NULL,
    task_id      TEXT NOT NULL,
    actor        TEXT NOT NULL,
    tool_name    TEXT NOT NULL,
    resource     TEXT NOT NULL,
    operation    TEXT NOT NULL,
    verdict      TEXT NOT NULL,
    policy_name  TEXT NOT NULL,
    reasoning    TEXT NOT NULL DEFAULT '',
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    prev_hash    TEXT NOT NULL,
    entry_hash   TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Strategic indexes for 1M+ audit_events scale (<=200ms p95)
CREATE INDEX IF NOT EXISTS idx_audit_events_assembly_created
    ON audit_events (assembly_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_events_assembly_seq
    ON audit_events (assembly_id, seq DESC);
CREATE INDEX IF NOT EXISTS idx_audit_events_revision_created
    ON audit_events (revision_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_events_assembly_block
    ON audit_events (assembly_id, created_at DESC) WHERE verdict = 'block';
CREATE INDEX IF NOT EXISTS idx_audit_events_revision_block
    ON audit_events (revision_id) WHERE verdict = 'block';
CREATE INDEX IF NOT EXISTS idx_audit_events_summary_cover
    ON audit_events (assembly_id, actor, policy_name, verdict) INCLUDE (created_at);
CREATE INDEX IF NOT EXISTS idx_audit_events_payload_gin
    ON audit_events USING GIN (payload_json);

-- 10. review_decisions
CREATE TABLE IF NOT EXISTS review_decisions (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    revision_id       UUID NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
    change_request_id UUID REFERENCES change_requests(id) ON DELETE SET NULL,
    reviewer          TEXT NOT NULL,
    decision          TEXT NOT NULL,
    comment           TEXT NOT NULL DEFAULT '',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_review_decisions_rev_created
    ON review_decisions (revision_id, created_at DESC);

-- 11. outbox_events (transactional event stream backing Go Exchange SSE)
CREATE TABLE IF NOT EXISTS outbox_events (
    id           BIGSERIAL PRIMARY KEY,
    event_type   TEXT NOT NULL,
    aggregate_id UUID NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    published_at TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_outbox_events_unpublished
    ON outbox_events (id ASC) WHERE published_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_outbox_events_created
    ON outbox_events (created_at DESC);
