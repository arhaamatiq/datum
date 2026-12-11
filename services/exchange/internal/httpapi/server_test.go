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

func setupTestServer(t *testing.T) (*Server, *db.Store, *events.Hub, func()) {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	store, err := db.NewStore(ctx, testDatabaseURL(), "")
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
