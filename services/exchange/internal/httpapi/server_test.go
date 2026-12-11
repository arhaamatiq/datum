package httpapi

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/arhaamatiq/datum/services/exchange/internal/auth"
	"github.com/arhaamatiq/datum/services/exchange/internal/db"
	"github.com/arhaamatiq/datum/services/exchange/internal/events"
	"github.com/arhaamatiq/datum/services/exchange/internal/metrics"
)

func testDatabaseURL() string {
	if v := os.Getenv("DATABASE_URL"); v != "" {
		return v
	}
	return "postgres://datum:datum_dev@localhost:55442/datum?sslmode=disable"
}

func setupTestServerWithRunner(t *testing.T, cadRunnerURL string) (*Server, *db.Store, *events.Hub, func()) {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	store, err := db.NewStore(ctx, testDatabaseURL(), cadRunnerURL)
	if err != nil {
		cancel()
		t.Skipf("postgres not available for integration test: %v", err)
	}
	collector := metrics.New()
	hub := events.NewHub(store, collector, 50*time.Millisecond)
	hub.Start(ctx)
	srv := NewServer(store, hub, collector, "test-secret", "*")
	return srv, store, hub, func() {
		cancel()
		store.Close()
	}
}

func setupTestServer(t *testing.T) (*Server, *db.Store, *events.Hub, func()) {
	return setupTestServerWithRunner(t, "")
}

func TestHealthMetricsAssembliesImpactAndAuth(t *testing.T) {
	srv, _, _, cleanup := setupTestServer(t)
	defer cleanup()

	ts := httptest.NewServer(srv.Handler())
	defer ts.Close()

	// 1. /health
	resp, err := http.Get(ts.URL + "/health")
	if err != nil {
		t.Fatalf("GET /health: %v", err)
	}
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 on /health, got %d", resp.StatusCode)
	}
	resp.Body.Close()

	// 2. /api/v1/assemblies
	resp, err = http.Get(ts.URL + "/api/v1/assemblies")
	if err != nil {
		t.Fatalf("GET /api/v1/assemblies: %v", err)
	}
	var asmResp struct {
		Assemblies []db.AssemblyRecord `json:"assemblies"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&asmResp); err != nil {
		t.Fatalf("decode assemblies: %v", err)
	}
	resp.Body.Close()
	if len(asmResp.Assemblies) == 0 {
		t.Fatalf("expected seeded assemblies, got 0")
	}

	var batteryID string
	for _, a := range asmResp.Assemblies {
		if a.Slug == "battery-pack-enclosure" {
			batteryID = a.ID
			break
		}
	}
	if batteryID == "" {
		t.Fatalf("seeded battery-pack-enclosure not found")
	}

	// 3. Recursive CTE impact tree endpoint
	resp, err = http.Get(fmt.Sprintf("%s/api/v1/impact/%s/lower_tray", ts.URL, batteryID))
	if err != nil {
		t.Fatalf("GET impact: %v", err)
	}
	var impResp struct {
		Impacted []db.ImpactNode `json:"impacted"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&impResp); err != nil {
		t.Fatalf("decode impact: %v", err)
	}
	resp.Body.Close()
	if len(impResp.Impacted) < 5 {
		t.Fatalf("expected multi-hop recursive impact tree (>=5 nodes), got %d", len(impResp.Impacted))
	}

	// 4. Role enforcement: engineer token must receive 403 Forbidden on commit
	engTok, _ := auth.SignToken("test-secret", auth.SessionClaims{User: "eng@datum.eng", Role: auth.RoleEngineer})
	req, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/v1/revisions/00000000-0000-0000-0000-000000000001/commit", bytes.NewBufferString(`{"expected_version":1}`))
	req.Header.Set("Authorization", "Bearer "+engTok)
	req.Header.Set("Content-Type", "application/json")
	resp, err = http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("POST commit as engineer: %v", err)
	}
	if resp.StatusCode != http.StatusForbidden {
		t.Fatalf("expected 403 for engineer role, got %d", resp.StatusCode)
	}
	resp.Body.Close()

	// 5. /metrics Prometheus exposition
	resp, err = http.Get(ts.URL + "/metrics")
	if err != nil {
		t.Fatalf("GET /metrics: %v", err)
	}
	var buf bytes.Buffer
	_, _ = buf.ReadFrom(resp.Body)
	resp.Body.Close()
	if !strings.Contains(buf.String(), "datum_exchange_http_requests_total") {
		t.Fatalf("expected Prometheus metrics output, got: %s", buf.String())
	}
}

func TestAtomicCommitConflictRestoreAndSSEReplay(t *testing.T) {
	srv, store, hub, cleanup := setupTestServer(t)
	defer cleanup()

	ctx := context.Background()
	ts := httptest.NewServer(srv.Handler())
	defer ts.Close()

	// Create an isolated ephemeral test assembly so seeded data stays untouched
	slug := fmt.Sprintf("test-ephemeral-%d", time.Now().UnixNano())
	var asmID, rev1ID, rev2ID string
	err := store.Pool().QueryRow(ctx, `
		INSERT INTO assemblies (slug, name, family, backend, current_version)
		VALUES ($1, 'Ephemeral OCC Test Assembly', 'test_family', 'opencascade', 1)
		RETURNING id::text`, slug).Scan(&asmID)
	if err != nil {
		t.Fatalf("insert test assembly: %v", err)
	}
	defer func() {
		// Note: audit_events is append-only so deleting assemblies cascades? Wait:
		// ON DELETE CASCADE triggers BEFORE DELETE on audit_events! So keep test
		// assembly marked archived instead of deleting audit_events.
		_, _ = store.Pool().Exec(ctx, `UPDATE assemblies SET status = 'archived' WHERE id = $1::uuid`, asmID)
	}()

	err = store.Pool().QueryRow(ctx, `
		INSERT INTO revisions (assembly_id, version, backend, status, volume_mm3, mass_kg, validation_passed, created_by)
		VALUES ($1::uuid, 1, 'opencascade', 'committed', 1000, 1.0, TRUE, 'test')
		RETURNING id::text`, asmID).Scan(&rev1ID)
	if err != nil {
		t.Fatalf("insert rev1: %v", err)
	}
	_, _ = store.Pool().Exec(ctx, `UPDATE assemblies SET current_revision_id = $1::uuid WHERE id = $2::uuid`, rev1ID, asmID)

	err = store.Pool().QueryRow(ctx, `
		INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, volume_mm3, mass_kg, validation_passed, created_by)
		VALUES ($1::uuid, $2::uuid, 2, 'opencascade', 'staged', 1050, 1.05, TRUE, 'test')
		RETURNING id::text`, asmID, rev1ID).Scan(&rev2ID)
	if err != nil {
		t.Fatalf("insert rev2: %v", err)
	}

	revTok, _ := auth.SignToken("test-secret", auth.SessionClaims{User: "lead@datum.eng", Role: auth.RoleReviewer})

	// Capture baseline outbox ID before commit
	beforeOutboxID, _ := store.MaxOutboxID(ctx)

	// 1. Stale version (expected_version=99) MUST fail with 409 Conflict
	staleReq, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/v1/revisions/"+rev2ID+"/commit", bytes.NewBufferString(`{"expected_version":99,"comment":"stale"}`))
	staleReq.Header.Set("Authorization", "Bearer "+revTok)
	staleReq.Header.Set("Content-Type", "application/json")
	staleResp, err := http.DefaultClient.Do(staleReq)
	if err != nil {
		t.Fatalf("stale commit request: %v", err)
	}
	if staleResp.StatusCode != http.StatusConflict {
		t.Fatalf("expected 409 Conflict on stale expected_version, got %d", staleResp.StatusCode)
	}
	staleResp.Body.Close()

	// 2. Valid commit with expected_version=1 MUST succeed and bump version to 2
	okReq, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/v1/revisions/"+rev2ID+"/commit", bytes.NewBufferString(`{"expected_version":1,"comment":"LGTM"}`))
	okReq.Header.Set("Authorization", "Bearer "+revTok)
	okReq.Header.Set("Content-Type", "application/json")
	okResp, err := http.DefaultClient.Do(okReq)
	if err != nil {
		t.Fatalf("valid commit request: %v", err)
	}
	if okResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 OK on valid commit, got %d", okResp.StatusCode)
	}
	var commitOut db.CommitResult
	_ = json.NewDecoder(okResp.Body).Decode(&commitOut)
	okResp.Body.Close()
	if commitOut.NewVersion != 2 {
		t.Fatalf("expected new_version=2, got %d", commitOut.NewVersion)
	}

	// 3. Atomic restore back to rev1 MUST succeed and bump version to 3
	restReq, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/v1/revisions/"+rev1ID+"/restore", bytes.NewBufferString(fmt.Sprintf(`{"assembly_id":"%s","comment":"rollback test"}`, asmID)))
	restReq.Header.Set("Authorization", "Bearer "+revTok)
	restReq.Header.Set("Content-Type", "application/json")
	restResp, err := http.DefaultClient.Do(restReq)
	if err != nil {
		t.Fatalf("restore request: %v", err)
	}
	if restResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 OK on restore, got %d", restResp.StatusCode)
	}
	var restoreOut db.RestoreResult
	_ = json.NewDecoder(restResp.Body).Decode(&restoreOut)
	restResp.Body.Close()
	if restoreOut.NewVersion != 3 || restoreOut.RestoredRevisionID != rev1ID {
		t.Fatalf("unexpected restore result: %+v", restoreOut)
	}

	hub.DrainOnce(ctx)

	// 4. SSE stream with Last-Event-ID = beforeOutboxID MUST replay both committed & restored events
	sseCtx, sseCancel := context.WithTimeout(ctx, 3*time.Second)
	defer sseCancel()
	sseReq, _ := http.NewRequestWithContext(sseCtx, http.MethodGet, fmt.Sprintf("%s/api/v1/events/stream?assemblyId=%s", ts.URL, asmID), nil)
	sseReq.Header.Set("Last-Event-ID", fmt.Sprintf("%d", beforeOutboxID))
	sseResp, err := http.DefaultClient.Do(sseReq)
	if err != nil {
		t.Fatalf("SSE request: %v", err)
	}
	defer sseResp.Body.Close()

	scanner := bufio.NewScanner(sseResp.Body)
	var gotEvents []string
	for scanner.Scan() {
		line := scanner.Text()
		if strings.HasPrefix(line, "event: ") {
			gotEvents = append(gotEvents, strings.TrimPrefix(line, "event: "))
			if len(gotEvents) >= 2 {
				break
			}
		}
	}
	if len(gotEvents) < 2 || gotEvents[0] != "revision.committed" || gotEvents[1] != "revision.restored" {
		t.Fatalf("expected replayed [revision.committed, revision.restored], got %v", gotEvents)
	}
}

func TestExecuteChangeRequestRunnerUnavailableReturns503AndZeroFabrication(t *testing.T) {
	// Point CAD_RUNNER_URL to a closed local server so proxy fails immediately
	deadSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {}))
	deadURL := deadSrv.URL + "/api/v1/execute"
	deadSrv.Close()

	srv, store, _, cleanup := setupTestServerWithRunner(t, deadURL)
	defer cleanup()

	ctx := context.Background()
	ts := httptest.NewServer(srv.Handler())
	defer ts.Close()

	slug := fmt.Sprintf("test-unavail-%d", time.Now().UnixNano())
	var asmID, crID string
	if err := store.Pool().QueryRow(ctx, `
		INSERT INTO assemblies (slug, name, family, backend, current_version)
		VALUES ($1, 'Runner Unavail Test', 'test_family', 'opencascade', 1)
		RETURNING id::text`, slug).Scan(&asmID); err != nil {
		t.Fatalf("insert assembly: %v", err)
	}
	defer func() {
		_, _ = store.Pool().Exec(ctx, `UPDATE assemblies SET status = 'archived' WHERE id = $1::uuid`, asmID)
	}()

	if err := store.Pool().QueryRow(ctx, `
		INSERT INTO change_requests (assembly_id, title, prompt, requester, status, base_version)
		VALUES ($1::uuid, 'Test CR offline runner', 'Widen rib by 1mm', 'eng@datum.eng', 'open', 1)
		RETURNING id::text`, asmID).Scan(&crID); err != nil {
		t.Fatalf("insert change_request: %v", err)
	}

	beforeOutboxID, _ := store.MaxOutboxID(ctx)

	resp, err := http.Post(
		ts.URL+"/api/v1/change-requests/"+crID+"/execute",
		"application/json",
		bytes.NewBufferString(`{"mode":"parallel_swarm","agent_count":4,"backend":"opencascade"}`),
	)
	if err != nil {
		t.Fatalf("POST execute: %v", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusServiceUnavailable {
		t.Fatalf("expected 503 Service Unavailable when CAD runner is offline, got %d", resp.StatusCode)
	}
	var errBody struct {
		Error          string `json:"error"`
		ExecutionRunID string `json:"execution_run_id"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&errBody); err != nil {
		t.Fatalf("decode 503 response: %v", err)
	}
	if errBody.Error != "cad_runner_unavailable" || errBody.ExecutionRunID == "" {
		t.Fatalf("unexpected 503 body: %+v", errBody)
	}

	// Verify execution_runs row recorded honestly with zero fabricated telemetry
	var (
		runStatus   string
		revID       *string
		modelCalls  int
		tokenUsage  int
		errMsg      *string
	)
	if err := store.Pool().QueryRow(ctx, `
		SELECT status, revision_id::text, model_calls, token_usage, error_message
		FROM execution_runs WHERE id = $1::uuid`, errBody.ExecutionRunID,
	).Scan(&runStatus, &revID, &modelCalls, &tokenUsage, &errMsg); err != nil {
		t.Fatalf("query execution_runs: %v", err)
	}
	if runStatus != "runner_unavailable" {
		t.Fatalf("expected status='runner_unavailable', got %q", runStatus)
	}
	if revID != nil {
		t.Fatalf("expected revision_id IS NULL when runner unavailable, got %q", *revID)
	}
	if modelCalls != 0 || tokenUsage != 0 {
		t.Fatalf("expected 0 model_calls and 0 token_usage, got %d / %d", modelCalls, tokenUsage)
	}
	if errMsg == nil || *errMsg != "CAD runner unavailable" {
		t.Fatalf("unexpected error_message: %v", errMsg)
	}

	// Verify ZERO fake revisions were staged
	var revCount int
	if err := store.Pool().QueryRow(ctx, `SELECT COUNT(*) FROM revisions WHERE change_request_id = $1::uuid`, crID).Scan(&revCount); err != nil {
		t.Fatalf("count revisions: %v", err)
	}
	if revCount != 0 {
		t.Fatalf("expected 0 revisions staged when runner unavailable, got %d", revCount)
	}

	// Verify honest execution.runner_unavailable outbox event was emitted
	eventsSince, err := store.FetchOutboxSince(ctx, beforeOutboxID, 50)
	if err != nil {
		t.Fatalf("fetch outbox: %v", err)
	}
	foundUnavail := false
	for _, ev := range eventsSince {
		if ev.AggregateID == asmID && ev.EventType == "execution.runner_unavailable" {
			foundUnavail = true
			break
		}
	}
	if !foundUnavail {
		t.Fatalf("expected execution.runner_unavailable outbox event for assembly %s", asmID)
	}
}

func TestExecuteChangeRequestProxiesToCADRunner(t *testing.T) {
	var hitPath string
	mockRunner := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hitPath = r.URL.Path
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"execution_run_id":  "11111111-1111-1111-1111-111111111111",
			"revision_id":       "22222222-2222-2222-2222-222222222222",
			"status":            "staged",
			"validation_passed": true,
			"wall_clock_ms":     42.5,
		})
	}))
	defer mockRunner.Close()

	srv, store, _, cleanup := setupTestServerWithRunner(t, mockRunner.URL+"/api/v1/execute")
	defer cleanup()

	ctx := context.Background()
	ts := httptest.NewServer(srv.Handler())
	defer ts.Close()

	slug := fmt.Sprintf("test-proxy-%d", time.Now().UnixNano())
	var asmID, crID string
	if err := store.Pool().QueryRow(ctx, `
		INSERT INTO assemblies (slug, name, family, backend, current_version)
		VALUES ($1, 'Proxy Test', 'test_family', 'opencascade', 1)
		RETURNING id::text`, slug).Scan(&asmID); err != nil {
		t.Fatalf("insert assembly: %v", err)
	}
	defer func() {
		_, _ = store.Pool().Exec(ctx, `UPDATE assemblies SET status = 'archived' WHERE id = $1::uuid`, asmID)
	}()

	if err := store.Pool().QueryRow(ctx, `
		INSERT INTO change_requests (assembly_id, title, prompt, requester, status, base_version)
		VALUES ($1::uuid, 'Test CR live runner', 'Widen rib by 1mm', 'eng@datum.eng', 'open', 1)
		RETURNING id::text`, asmID).Scan(&crID); err != nil {
		t.Fatalf("insert change_request: %v", err)
	}

	resp, err := http.Post(
		ts.URL+"/api/v1/change-requests/"+crID+"/execute",
		"application/json",
		bytes.NewBufferString(`{"mode":"single_agent","agent_count":1,"backend":"opencascade"}`),
	)
	if err != nil {
		t.Fatalf("POST execute: %v", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusAccepted {
		t.Fatalf("expected 202 Accepted from proxied runner, got %d", resp.StatusCode)
	}
	if hitPath != "/api/v1/execute" {
		t.Fatalf("expected proxy to hit /api/v1/execute, got %q", hitPath)
	}
	var out db.ExecuteResult
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if out.Runner != "python_cad_runner" || out.RevisionID != "22222222-2222-2222-2222-222222222222" {
		t.Fatalf("unexpected proxied ExecuteResult: %+v", out)
	}
}

func TestHardenedCommitAndRestoreGuards(t *testing.T) {
	srv, store, _, cleanup := setupTestServer(t)
	defer cleanup()

	ctx := context.Background()
	ts := httptest.NewServer(srv.Handler())
	defer ts.Close()

	slug := fmt.Sprintf("test-guards-%d", time.Now().UnixNano())
	var asmID, rev1ID, rev2ID, staleRevID, unvalRevID, rejectedRevID string
	if err := store.Pool().QueryRow(ctx, `
		INSERT INTO assemblies (slug, name, family, backend, current_version)
		VALUES ($1, 'Hardened Guards Test', 'test_family', 'opencascade', 1)
		RETURNING id::text`, slug).Scan(&asmID); err != nil {
		t.Fatalf("insert assembly: %v", err)
	}
	defer func() {
		_, _ = store.Pool().Exec(ctx, `UPDATE assemblies SET status = 'archived' WHERE id = $1::uuid`, asmID)
	}()

	_ = store.Pool().QueryRow(ctx, `
		INSERT INTO revisions (assembly_id, version, backend, status, validation_passed, created_by)
		VALUES ($1::uuid, 1, 'opencascade', 'committed', TRUE, 'test')
		RETURNING id::text`, asmID).Scan(&rev1ID)
	_, _ = store.Pool().Exec(ctx, `UPDATE assemblies SET current_revision_id = $1::uuid WHERE id = $2::uuid`, rev1ID, asmID)

	// Valid rev2 on top of rev1, plus staleRev also parented on rev1
	_ = store.Pool().QueryRow(ctx, `
		INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
		VALUES ($1::uuid, $2::uuid, 2, 'opencascade', 'staged', TRUE, 'test')
		RETURNING id::text`, asmID, rev1ID).Scan(&rev2ID)
	_ = store.Pool().QueryRow(ctx, `
		INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
		VALUES ($1::uuid, $2::uuid, 2, 'opencascade', 'staged', TRUE, 'test')
		RETURNING id::text`, asmID, rev1ID).Scan(&staleRevID)

	revTok, _ := auth.SignToken("test-secret", auth.SessionClaims{User: "lead@datum.eng", Role: auth.RoleReviewer})

	// Commit rev2 -> assembly head is now rev2 (version 2)
	commitReq := func(revID string, ver int) *http.Response {
		req, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/v1/revisions/"+revID+"/commit", bytes.NewBufferString(fmt.Sprintf(`{"expected_version":%d,"comment":"test"}`, ver)))
		req.Header.Set("Authorization", "Bearer "+revTok)
		req.Header.Set("Content-Type", "application/json")
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatalf("commit %s: %v", revID, err)
		}
		return resp
	}

	r := commitReq(rev2ID, 1)
	r.Body.Close()
	if r.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 committing valid rev2, got %d", r.StatusCode)
	}

	// 1. Stale lineage commit MUST fail with 409 Conflict even when caller passes current version=2
	r = commitReq(staleRevID, 2)
	r.Body.Close()
	if r.StatusCode != http.StatusConflict {
		t.Fatalf("expected 409 Conflict on stale lineage commit, got %d", r.StatusCode)
	}

	// 2. Unvalidated revision (parent=rev2, validation_passed=FALSE) MUST fail with 422
	_ = store.Pool().QueryRow(ctx, `
		INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
		VALUES ($1::uuid, $2::uuid, 3, 'opencascade', 'staged', FALSE, 'test')
		RETURNING id::text`, asmID, rev2ID).Scan(&unvalRevID)
	r = commitReq(unvalRevID, 2)
	r.Body.Close()
	if r.StatusCode != http.StatusUnprocessableEntity {
		t.Fatalf("expected 422 Unprocessable Entity on unvalidated commit, got %d", r.StatusCode)
	}

	// 3. Restoring a rejected revision MUST fail with 422
	_ = store.Pool().QueryRow(ctx, `
		INSERT INTO revisions (assembly_id, parent_revision_id, version, backend, status, validation_passed, created_by)
		VALUES ($1::uuid, $2::uuid, 3, 'opencascade', 'rejected', FALSE, 'test')
		RETURNING id::text`, asmID, rev2ID).Scan(&rejectedRevID)
	restReq, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/v1/revisions/"+rejectedRevID+"/restore", bytes.NewBufferString(fmt.Sprintf(`{"assembly_id":"%s","comment":"bad restore"}`, asmID)))
	restReq.Header.Set("Authorization", "Bearer "+revTok)
	restReq.Header.Set("Content-Type", "application/json")
	restResp, err := http.DefaultClient.Do(restReq)
	if err != nil {
		t.Fatalf("restore rejected: %v", err)
	}
	restResp.Body.Close()
	if restResp.StatusCode != http.StatusUnprocessableEntity {
		t.Fatalf("expected 422 Unprocessable Entity restoring rejected revision, got %d", restResp.StatusCode)
	}
}

func TestComputeAuditHashMatchesPostgresAndBlocksPipeInjection(t *testing.T) {
	_, store, _, cleanup := setupTestServer(t)
	defer cleanup()

	ctx := context.Background()
	asmUUID := "11111111-2222-3333-4444-555555555555"
	prev := strings.Repeat("0", 64)
	payload := map[string]any{
		"decision_id": "abc-123",
		"new_version": 2,
		"nested":      map[string]any{"b": true, "aa": "<tag>&\"quote\"|pipe"},
	}
	payloadRaw, _ := json.Marshal(payload)

	var pgHash string
	err := store.Pool().QueryRow(ctx, `
		SELECT fn_compute_audit_hash($1, $2::uuid, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb)`,
		prev, asmUUID, "task|1", "actor|A", "tool_x", "res@1", "commit", "allow", "pol_1",
		"Approved with \"quotes\" & <checks> | safe", string(payloadRaw),
	).Scan(&pgHash)
	if err != nil {
		t.Fatalf("query fn_compute_audit_hash: %v", err)
	}

	goHash := db.ComputeAuditHash(
		prev, asmUUID, "task|1", "actor|A", "tool_x", "res@1", "commit", "allow", "pol_1",
		"Approved with \"quotes\" & <checks> | safe", payload,
	)
	if goHash != pgHash {
		t.Fatalf("Go/Postgres audit hash mismatch:\n  go: %s\n  pg: %s", goHash, pgHash)
	}

	// Pipe delimiter injection immunity: ("a|b", "c") MUST NOT collide with ("a", "b|c")
	h1 := db.ComputeAuditHash(prev, asmUUID, "t1", "a|b", "c", "r", "op", "allow", "pol", "", nil)
	h2 := db.ComputeAuditHash(prev, asmUUID, "t1", "a", "b|c", "r", "op", "allow", "pol", "", nil)
	if h1 == h2 {
		t.Fatalf("pipe delimiter injection collision detected: %s == %s", h1, h2)
	}
}
