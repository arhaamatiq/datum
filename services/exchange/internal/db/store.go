package db

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"sort"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

var (
	ErrVersionConflict   = errors.New("optimistic concurrency version conflict")
	ErrNotFound          = errors.New("resource not found")
	ErrInvalidState      = errors.New("invalid revision state")
	ErrRunnerUnavailable = errors.New("cad runner unavailable")
)

// RunnerUnavailableError carries the recorded execution_runs ID when the live
// OpenCASCADE/SOLIDWORKS runner cannot be reached, so callers return HTTP 503
// without fabricating any revision or telemetry.
type RunnerUnavailableError struct {
	ExecutionRunID string
	Cause          error
}

func (e *RunnerUnavailableError) Error() string {
	if e.Cause != nil {
		return fmt.Sprintf("cad runner unavailable (execution_run_id=%s): %v", e.ExecutionRunID, e.Cause)
	}
	return fmt.Sprintf("cad runner unavailable (execution_run_id=%s)", e.ExecutionRunID)
}

func (e *RunnerUnavailableError) Unwrap() error {
	return ErrRunnerUnavailable
}

type Store struct {
	pool         *pgxpool.Pool
	databaseURL  string
	cadRunnerURL string
	httpClient   *http.Client
}

func NewStore(ctx context.Context, databaseURL, cadRunnerURL string) (*Store, error) {
	cfg, err := pgxpool.ParseConfig(databaseURL)
	if err != nil {
		return nil, fmt.Errorf("parse database url: %w", err)
	}
	cfg.MaxConns = 25
	cfg.MinConns = 2
	cfg.MaxConnLifetime = 30 * time.Minute

	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, fmt.Errorf("connect postgres pool: %w", err)
	}
	if err := pool.Ping(ctx); err != nil {
		pool.Close()
		return nil, fmt.Errorf("ping postgres: %w", err)
	}
	return &Store{
		pool:         pool,
		databaseURL:  databaseURL,
		cadRunnerURL: strings.TrimRight(strings.TrimSpace(cadRunnerURL), "/"),
		httpClient:   &http.Client{Timeout: 30 * time.Second},
	}, nil
}

func (s *Store) Close()                         { s.pool.Close() }
func (s *Store) Pool() *pgxpool.Pool            { return s.pool }
func (s *Store) DatabaseURL() string            { return s.databaseURL }
func (s *Store) Ping(ctx context.Context) error { return s.pool.Ping(ctx) }

type AssemblyRecord struct {
	ID                string    `json:"id"`
	Slug              string    `json:"slug"`
	Name              string    `json:"name"`
	Family            string    `json:"family"`
	Backend           string    `json:"backend"`
	SourcePath        *string   `json:"source_path"`
	CurrentRevisionID *string   `json:"current_revision_id"`
	CurrentVersion    int32     `json:"current_version"`
	Status            string    `json:"status"`
	CreatedAt         time.Time `json:"created_at"`
	UpdatedAt         time.Time `json:"updated_at"`
}

type ImpactNode struct {
	ComponentID    string          `json:"component_id"`
	ComponentKey   string          `json:"component_key"`
	ComponentName  string          `json:"component_name"`
	OwnerGroup     string          `json:"owner_group"`
	Material       string          `json:"material"`
	Depth          int32           `json:"depth"`
	ConstraintKind string          `json:"constraint_kind"`
	MinClearanceMm float64         `json:"min_clearance_mm"`
	ToleranceMm    float64         `json:"tolerance_mm"`
	ImpactPath     []string        `json:"impact_path"`
	ViaParams      json.RawMessage `json:"via_params"`
}

type CommitResult struct {
	RevisionID   string    `json:"revision_id"`
	AssemblyID   string    `json:"assembly_id"`
	NewVersion   int32     `json:"new_version"`
	DecisionID   string    `json:"decision_id"`
	AuditEventID string    `json:"audit_event_id"`
	OutboxID     int64     `json:"outbox_id"`
	CommittedAt  time.Time `json:"committed_at"`
}

type RestoreResult struct {
	AssemblyID         string  `json:"assembly_id"`
	RestoredRevisionID string  `json:"restored_revision_id"`
	PreviousRevisionID *string `json:"previous_revision_id"`
	NewVersion         int32   `json:"new_version"`
	DecisionID         string  `json:"decision_id"`
	AuditEventID       string  `json:"audit_event_id"`
	OutboxID           int64   `json:"outbox_id"`
}

type OutboxEvent struct {
	ID          int64           `json:"id"`
	EventType   string          `json:"event_type"`
	AggregateID string          `json:"aggregate_id"`
	PayloadJSON json.RawMessage `json:"payload_json"`
	PublishedAt *time.Time      `json:"published_at,omitempty"`
	CreatedAt   time.Time       `json:"created_at"`
}

type ExecuteResult struct {
	ExecutionRunID    string  `json:"execution_run_id"`
	ChangeRequestID   string  `json:"change_request_id"`
	RevisionID        string  `json:"revision_id"`
	Version           int32   `json:"version,omitempty"`
	Status            string  `json:"status"`
	ValidationPassed  bool    `json:"validation_passed"`
	InterferenceCount int32   `json:"interference_count,omitempty"`
	Mode              string  `json:"mode"`
	AgentCount        int32   `json:"agent_count"`
	WallClockMs       float64 `json:"wall_clock_ms,omitempty"`
	Runner            string  `json:"runner"`
}

func encodeJSONStringNoHTML(s string) string {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(s)
	return strings.TrimSuffix(buf.String(), "\n")
}

// CanonicalPgJsonbText serializes a JSON-compatible value into the exact text
// format emitted by PostgreSQL's jsonb::text cast (keys ordered by UTF-8 byte
// length then bytewise lexicographical order, ": " and ", " delimiters, no HTML
// escaping), guaranteeing bit-for-bit hash parity with fn_compute_audit_hash().
func CanonicalPgJsonbText(v any) (string, error) {
	if v == nil {
		return "null", nil
	}
	raw, err := json.Marshal(v)
	if err != nil {
		return "", err
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var normalized any
	if err := dec.Decode(&normalized); err != nil {
		return "", err
	}
	var sb strings.Builder
	writePgJsonbValue(&sb, normalized)
	return sb.String(), nil
}

func writePgJsonbValue(sb *strings.Builder, v any) {
	switch x := v.(type) {
	case nil:
		sb.WriteString("null")
	case bool:
		if x {
			sb.WriteString("true")
		} else {
			sb.WriteString("false")
		}
	case json.Number:
		sb.WriteString(x.String())
	case string:
		sb.WriteString(encodeJSONStringNoHTML(x))
	case []any:
		sb.WriteByte('[')
		for i, elem := range x {
			if i > 0 {
				sb.WriteString(", ")
			}
			writePgJsonbValue(sb, elem)
		}
		sb.WriteByte(']')
	case map[string]any:
		sb.WriteByte('{')
		keys := make([]string, 0, len(x))
		for k := range x {
			keys = append(keys, k)
		}
		sort.Slice(keys, func(i, j int) bool {
			if len(keys[i]) != len(keys[j]) {
				return len(keys[i]) < len(keys[j])
			}
			return keys[i] < keys[j]
		})
		for i, k := range keys {
			if i > 0 {
				sb.WriteString(", ")
			}
			sb.WriteString(encodeJSONStringNoHTML(k))
			sb.WriteString(": ")
			writePgJsonbValue(sb, x[k])
		}
		sb.WriteByte('}')
	default:
		sb.WriteString("null")
	}
}

// ComputeAuditHash computes the canonical JSONB SHA-256 digest matching
// PostgreSQL fn_compute_audit_hash() and TypeScript computeAuditHash().
func ComputeAuditHash(
	prevHash, assemblyID, taskID, actor, toolName, resource, operation, verdict, policyName, reasoning string,
	payload any,
) string {
	if payload == nil {
		payload = map[string]any{}
	}
	obj := map[string]any{
		"prev_hash":   prevHash,
		"assembly_id": assemblyID,
		"task_id":     taskID,
		"actor":       actor,
		"tool_name":   toolName,
		"resource":    resource,
		"operation":   operation,
		"verdict":     verdict,
		"policy_name": policyName,
		"reasoning":   reasoning,
		"payload":     payload,
	}
	canonical, err := CanonicalPgJsonbText(obj)
	if err != nil {
		return ""
	}
	sum := sha256.Sum256([]byte(canonical))
	return hex.EncodeToString(sum[:])
}

func (s *Store) ListAssemblies(ctx context.Context, limit int32, statusFilter string) ([]AssemblyRecord, error) {
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	var (
		rows pgx.Rows
		err  error
	)
	if statusFilter != "" {
		rows, err = s.pool.Query(ctx, `
			SELECT id::text, slug, name, family, backend, source_path,
			       current_revision_id::text, current_version, status, created_at, updated_at
			FROM assemblies
			WHERE status = $1
			ORDER BY updated_at DESC
			LIMIT $2`, statusFilter, limit)
	} else {
		rows, err = s.pool.Query(ctx, `
			SELECT id::text, slug, name, family, backend, source_path,
			       current_revision_id::text, current_version, status, created_at, updated_at
			FROM assemblies
			ORDER BY updated_at DESC
			LIMIT $1`, limit)
	}
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := make([]AssemblyRecord, 0, limit)
	for rows.Next() {
		var a AssemblyRecord
		if err := rows.Scan(
			&a.ID, &a.Slug, &a.Name, &a.Family, &a.Backend, &a.SourcePath,
			&a.CurrentRevisionID, &a.CurrentVersion, &a.Status, &a.CreatedAt, &a.UpdatedAt,
		); err != nil {
			return nil, err
		}
		out = append(out, a)
	}
	return out, rows.Err()
}

func (s *Store) GetComponentImpact(ctx context.Context, assemblyID, componentKey string) ([]ImpactNode, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT component_id::text, component_key, component_name, owner_group, material,
		       depth, constraint_kind, min_clearance_mm, tolerance_mm, impact_path, via_params
		FROM fn_component_impact_tree($1::uuid, $2)
		ORDER BY depth ASC, component_key ASC`, assemblyID, componentKey)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := make([]ImpactNode, 0, 16)
	for rows.Next() {
		var n ImpactNode
		if err := rows.Scan(
			&n.ComponentID, &n.ComponentKey, &n.ComponentName, &n.OwnerGroup, &n.Material,
			&n.Depth, &n.ConstraintKind, &n.MinClearanceMm, &n.ToleranceMm, &n.ImpactPath, &n.ViaParams,
		); err != nil {
			return nil, err
		}
		out = append(out, n)
	}
	return out, rows.Err()
}

func mapPgErr(err error) error {
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) {
		switch pgErr.Code {
		case "40001":
			return fmt.Errorf("%w: %s", ErrVersionConflict, pgErr.Message)
		case "P0002":
			return fmt.Errorf("%w: %s", ErrNotFound, pgErr.Message)
		case "22023", "22P02":
			return fmt.Errorf("%w: %s", ErrInvalidState, pgErr.Message)
		}
	}
	return err
}

func (s *Store) CommitRevisionAtomic(ctx context.Context, revisionID string, expectedVersion int32, reviewer, comment string) (*CommitResult, error) {
	var res CommitResult
	err := s.pool.QueryRow(ctx, `
		SELECT revision_id::text, assembly_id::text, new_version,
		       decision_id::text, audit_event_id::text, outbox_id, committed_at
		FROM fn_commit_revision_atomic($1::uuid, $2, $3, $4)`,
		revisionID, expectedVersion, reviewer, comment,
	).Scan(
		&res.RevisionID, &res.AssemblyID, &res.NewVersion,
		&res.DecisionID, &res.AuditEventID, &res.OutboxID, &res.CommittedAt,
	)
	if err != nil {
		return nil, mapPgErr(err)
	}
	return &res, nil
}

func (s *Store) RestoreRevisionAtomic(ctx context.Context, assemblyID, targetRevisionID, reviewer, comment string) (*RestoreResult, error) {
	var res RestoreResult
	err := s.pool.QueryRow(ctx, `
		SELECT assembly_id::text, restored_revision_id::text, previous_revision_id::text,
		       new_version, decision_id::text, audit_event_id::text, outbox_id
		FROM fn_restore_revision_atomic($1::uuid, $2::uuid, $3, $4)`,
		assemblyID, targetRevisionID, reviewer, comment,
	).Scan(
		&res.AssemblyID, &res.RestoredRevisionID, &res.PreviousRevisionID,
		&res.NewVersion, &res.DecisionID, &res.AuditEventID, &res.OutboxID,
	)
	if err != nil {
		return nil, mapPgErr(err)
	}
	return &res, nil
}

// FetchOutboxSince returns acknowledged outbox events with id > afterID in ascending order.
func (s *Store) FetchOutboxSince(ctx context.Context, afterID int64, limit int) ([]OutboxEvent, error) {
	if limit <= 0 || limit > 500 {
		limit = 200
	}
	rows, err := s.pool.Query(ctx, `
		SELECT id, event_type, aggregate_id::text, payload_json, published_at, created_at
		FROM outbox_events
		WHERE id > $1
		ORDER BY id ASC
		LIMIT $2`, afterID, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := make([]OutboxEvent, 0, limit)
	for rows.Next() {
		var ev OutboxEvent
		if err := rows.Scan(&ev.ID, &ev.EventType, &ev.AggregateID, &ev.PayloadJSON, &ev.PublishedAt, &ev.CreatedAt); err != nil {
			return nil, err
		}
		out = append(out, ev)
	}
	return out, rows.Err()
}

func (s *Store) MaxOutboxID(ctx context.Context) (int64, error) {
	var id int64
	err := s.pool.QueryRow(ctx, `SELECT COALESCE(MAX(id), 0) FROM outbox_events`).Scan(&id)
	return id, err
}

func (s *Store) MarkOutboxPublished(ctx context.Context, ids []int64) error {
	if len(ids) == 0 {
		return nil
	}
	_, err := s.pool.Exec(ctx, `
		UPDATE outbox_events
		SET published_at = NOW()
		WHERE id = ANY($1) AND published_at IS NULL`, ids)
	return err
}

// ExecuteChangeRequest proxies execution strictly to the live CAD Runner
// (CAD_RUNNER_URL, default http://localhost:8095/api/v1/execute) for genuine
// OpenCASCADE/SOLIDWORKS execution. If the CAD runner is unavailable, it fails
// loudly: records an honest execution_runs row with status='runner_unavailable'
// (model_calls=0, token_usage=0), emits an execution.runner_unavailable outbox
// event, stages NO fake revision, and returns *RunnerUnavailableError.
func (s *Store) ExecuteChangeRequest(ctx context.Context, crID, mode string, agentCount int32, backend string) (*ExecuteResult, error) {
	if mode == "" {
		mode = "single_agent"
	}
	if agentCount <= 0 {
		if mode == "parallel_swarm" {
			agentCount = 4
		} else {
			agentCount = 1
		}
	}

	var (
		assemblyID      string
		assemblySlug    string
		assemblyBackend string
		title           string
	)
	err := s.pool.QueryRow(ctx, `
		SELECT cr.assembly_id::text, a.slug, a.backend, cr.title
		FROM change_requests cr
		JOIN assemblies a ON a.id = cr.assembly_id
		WHERE cr.id = $1::uuid`, crID,
	).Scan(&assemblyID, &assemblySlug, &assemblyBackend, &title)
	if err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, fmt.Errorf("%w: change request %s", ErrNotFound, crID)
		}
		return nil, mapPgErr(err)
	}
	if backend == "" {
		backend = assemblyBackend
	}

	start := time.Now()
	proxied, proxyErr := s.proxyCADRunner(ctx, crID, assemblyID, mode, agentCount, backend)
	if proxyErr == nil && proxied != nil {
		return proxied, nil
	}

	// Runner unavailable: fail loudly with zero fabricated geometry or telemetry.
	wallMs := int(time.Since(start).Milliseconds())
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback(ctx) }()

	var runID string
	err = tx.QueryRow(ctx, `
		INSERT INTO execution_runs (
			change_request_id, revision_id, mode, agent_count, status,
			wall_clock_ms, model_calls, token_usage, error_message, started_at, finished_at
		)
		VALUES ($1::uuid, NULL, $2, $3, 'runner_unavailable', $4, 0, 0, 'CAD runner unavailable', $5, NOW())
		RETURNING id::text`,
		crID, mode, agentCount, wallMs, start,
	).Scan(&runID)
	if err != nil {
		return nil, err
	}

	unavailPayload, _ := json.Marshal(map[string]any{
		"execution_run_id":  runID,
		"change_request_id": crID,
		"assembly_id":       assemblyID,
		"assembly_slug":     assemblySlug,
		"title":             title,
		"mode":              mode,
		"agent_count":       agentCount,
		"backend":           backend,
		"status":            "runner_unavailable",
		"error":             "CAD runner unavailable",
		"wall_clock_ms":     wallMs,
	})
	if _, err := tx.Exec(ctx, `
		INSERT INTO outbox_events (event_type, aggregate_id, payload_json)
		VALUES ('execution.runner_unavailable', $1::uuid, $2::jsonb)`,
		assemblyID, unavailPayload,
	); err != nil {
		return nil, err
	}

	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}

	return nil, &RunnerUnavailableError{
		ExecutionRunID: runID,
		Cause:          proxyErr,
	}
}

func (s *Store) cadRunnerExecuteEndpoint() (string, error) {
	if s.cadRunnerURL == "" {
		return "", errors.New("CAD_RUNNER_URL is not configured")
	}
	if strings.HasSuffix(s.cadRunnerURL, "/execute") {
		return s.cadRunnerURL, nil
	}
	return s.cadRunnerURL + "/api/v1/execute", nil
}

func (s *Store) proxyCADRunner(ctx context.Context, crID, assemblyID, mode string, agentCount int32, backend string) (*ExecuteResult, error) {
	endpoint, err := s.cadRunnerExecuteEndpoint()
	if err != nil {
		return nil, err
	}
	body, err := json.Marshal(map[string]any{
		"change_request_id": crID,
		"assembly_id":       assemblyID,
		"mode":              mode,
		"agent_count":       agentCount,
		"backend":           backend,
	})
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := s.httpClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		snippet, _ := io.ReadAll(io.LimitReader(resp.Body, 512))
		return nil, fmt.Errorf("cad runner HTTP %d: %s", resp.StatusCode, strings.TrimSpace(string(snippet)))
	}
	var out ExecuteResult
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		return nil, fmt.Errorf("decode cad runner response: %w", err)
	}
	if out.RevisionID == "" && out.ExecutionRunID == "" {
		return nil, errors.New("cad runner returned empty revision_id and execution_run_id")
	}
	if out.ChangeRequestID == "" {
		out.ChangeRequestID = crID
	}
	if out.Mode == "" {
		out.Mode = mode
	}
	if out.AgentCount == 0 {
		out.AgentCount = agentCount
	}
	out.Runner = "python_cad_runner"
	return &out, nil
}
