package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/arhaamatiq/datum/services/exchange/internal/auth"
	"github.com/arhaamatiq/datum/services/exchange/internal/db"
	"github.com/arhaamatiq/datum/services/exchange/internal/events"
	"github.com/arhaamatiq/datum/services/exchange/internal/metrics"
)

type Server struct {
	store      *db.Store
	hub        *events.Hub
	metrics    *metrics.Collector
	authSecret string
	corsOrigin string
	mux        *http.ServeMux
}

func NewServer(store *db.Store, hub *events.Hub, m *metrics.Collector, authSecret, corsOrigin string) *Server {
	s := &Server{
		store:      store,
		hub:        hub,
		metrics:    m,
		authSecret: authSecret,
		corsOrigin: corsOrigin,
		mux:        http.NewServeMux(),
	}
	s.routes()
	return s
}

func (s *Server) Handler() http.Handler {
	return s.corsMiddleware(s.metricsMiddleware(s.mux))
}

func (s *Server) routes() {
	s.mux.HandleFunc("GET /health", s.handleHealth)
	s.mux.Handle("GET /metrics", s.metrics)
	s.mux.HandleFunc("GET /api/v1/assemblies", s.handleListAssemblies)
	s.mux.HandleFunc("GET /api/v1/impact/{assemblyId}/{componentKey}", s.handleImpact)
	s.mux.HandleFunc("POST /api/v1/revisions/{id}/commit", s.handleCommitRevision)
	s.mux.HandleFunc("POST /api/v1/revisions/{id}/restore", s.handleRestoreRevision)
	s.mux.HandleFunc("POST /api/v1/change-requests/{id}/execute", s.handleExecuteChangeRequest)
	s.mux.HandleFunc("GET /api/v1/events/stream", s.handleEventStream)
}

func (s *Server) corsMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		origin := s.corsOrigin
		if origin == "" {
			origin = "*"
		}
		if reqOrigin := r.Header.Get("Origin"); reqOrigin != "" && origin == "*" {
			w.Header().Set("Access-Control-Allow-Origin", reqOrigin)
		} else {
			w.Header().Set("Access-Control-Allow-Origin", origin)
		}
		w.Header().Set("Access-Control-Allow-Credentials", "true")
		w.Header().Set("Access-Control-Allow-Headers", "Authorization, Content-Type, Last-Event-ID")
		w.Header().Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

type statusRecorder struct {
	http.ResponseWriter
	status int
}

func (r *statusRecorder) WriteHeader(code int) {
	r.status = code
	r.ResponseWriter.WriteHeader(code)
}

func (r *statusRecorder) Flush() {
	if f, ok := r.ResponseWriter.(http.Flusher); ok {
		f.Flush()
	}
}

func (s *Server) metricsMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		rec := &statusRecorder{ResponseWriter: w, status: http.StatusOK}
		next.ServeHTTP(rec, r)
		if s.metrics != nil && r.URL.Path != "/api/v1/events/stream" {
			s.metrics.ObserveHTTP(r.Method, normalizeRoute(r.URL.Path), rec.status, time.Since(start))
		}
	})
}

func normalizeRoute(path string) string {
	switch {
	case path == "/health" || path == "/metrics" || path == "/api/v1/assemblies":
		return path
	case strings.HasPrefix(path, "/api/v1/impact/"):
		return "/api/v1/impact/:assemblyId/:componentKey"
	case strings.HasSuffix(path, "/commit"):
		return "/api/v1/revisions/:id/commit"
	case strings.HasSuffix(path, "/restore"):
		return "/api/v1/revisions/:id/restore"
	case strings.HasSuffix(path, "/execute"):
		return "/api/v1/change-requests/:id/execute"
	default:
		return path
	}
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	dbErr := s.store.Ping(ctx)
	if dbErr != nil {
		writeJSON(w, http.StatusServiceUnavailable, map[string]any{
			"status":      "degraded",
			"database_ok": false,
			"error":       dbErr.Error(),
		})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"status":             "ok",
		"database_ok":        true,
		"listener_connected": s.hub.IsListening(),
		"active_subscribers": s.hub.ActiveSubscribers(),
	})
}

func (s *Server) handleListAssemblies(w http.ResponseWriter, r *http.Request) {
	limit := int32(50)
	if q := r.URL.Query().Get("limit"); q != "" {
		if parsed, err := strconv.Atoi(q); err == nil && parsed > 0 {
			limit = int32(parsed)
		}
	}
	statusFilter := r.URL.Query().Get("status")
	items, err := s.store.ListAssemblies(r.Context(), limit, statusFilter)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]any{"error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"assemblies": items, "count": len(items)})
}

func (s *Server) handleImpact(w http.ResponseWriter, r *http.Request) {
	assemblyID := r.PathValue("assemblyId")
	componentKey := r.PathValue("componentKey")
	if assemblyID == "" || componentKey == "" {
		writeJSON(w, http.StatusBadRequest, map[string]any{"error": "assemblyId and componentKey are required"})
		return
	}
	nodes, err := s.store.GetComponentImpact(r.Context(), assemblyID, componentKey)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"assembly_id":          assemblyID,
		"origin_component_key": componentKey,
		"impacted":             nodes,
		"count":                len(nodes),
	})
}

func (s *Server) requireReviewer(w http.ResponseWriter, r *http.Request) (*auth.SessionClaims, bool) {
	claims, err := auth.ExtractFromRequest(r, s.authSecret)
	if err != nil {
		writeJSON(w, http.StatusUnauthorized, map[string]any{"error": err.Error()})
		return nil, false
	}
	if claims.Role != auth.RoleReviewer {
		writeJSON(w, http.StatusForbidden, map[string]any{
			"error": "reviewer role required for atomic commit or restore actions",
			"role":  claims.Role,
		})
		return nil, false
	}
	return claims, true
}

func (s *Server) handleCommitRevision(w http.ResponseWriter, r *http.Request) {
	claims, ok := s.requireReviewer(w, r)
	if !ok {
		return
	}
	revID := r.PathValue("id")
	var req struct {
		ExpectedVersion int32  `json:"expected_version"`
		Comment         string `json:"comment"`
		Reviewer        string `json:"reviewer"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"error": "invalid json body"})
		return
	}
	reviewer := claims.User
	if reviewer == "" {
		reviewer = req.Reviewer
	}
	if reviewer == "" {
		reviewer = "reviewer@datum.eng"
	}

	res, err := s.store.CommitRevisionAtomic(r.Context(), revID, req.ExpectedVersion, reviewer, req.Comment)
	if err != nil {
		switch {
		case errors.Is(err, db.ErrVersionConflict):
			if s.metrics != nil {
				s.metrics.IncCommitConflict()
			}
			writeJSON(w, http.StatusConflict, map[string]any{"error": err.Error(), "code": "VERSION_CONFLICT"})
		case errors.Is(err, db.ErrNotFound):
			writeJSON(w, http.StatusNotFound, map[string]any{"error": err.Error()})
		case errors.Is(err, db.ErrInvalidState):
			writeJSON(w, http.StatusUnprocessableEntity, map[string]any{"error": err.Error()})
		default:
			writeJSON(w, http.StatusInternalServerError, map[string]any{"error": err.Error()})
		}
		return
	}
	if s.metrics != nil {
		s.metrics.IncCommitSuccess()
	}
	s.hub.TriggerWakeup()
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleRestoreRevision(w http.ResponseWriter, r *http.Request) {
	claims, ok := s.requireReviewer(w, r)
	if !ok {
		return
	}
	targetRevID := r.PathValue("id")
	var req struct {
		AssemblyID string `json:"assembly_id"`
		Comment    string `json:"comment"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"error": "invalid json body"})
		return
	}
	if req.AssemblyID == "" {
		writeJSON(w, http.StatusBadRequest, map[string]any{"error": "assembly_id is required"})
		return
	}
	reviewer := claims.User
	if reviewer == "" {
		reviewer = "reviewer@datum.eng"
	}
	res, err := s.store.RestoreRevisionAtomic(r.Context(), req.AssemblyID, targetRevID, reviewer, req.Comment)
	if err != nil {
		switch {
		case errors.Is(err, db.ErrNotFound):
			writeJSON(w, http.StatusNotFound, map[string]any{"error": err.Error()})
		case errors.Is(err, db.ErrInvalidState):
			writeJSON(w, http.StatusUnprocessableEntity, map[string]any{"error": err.Error()})
		default:
			writeJSON(w, http.StatusInternalServerError, map[string]any{"error": err.Error()})
		}
		return
	}
	if s.metrics != nil {
		s.metrics.IncRestoreSuccess()
	}
	s.hub.TriggerWakeup()
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) handleExecuteChangeRequest(w http.ResponseWriter, r *http.Request) {
	crID := r.PathValue("id")
	var req struct {
		Mode       string `json:"mode"`
		AgentCount int32  `json:"agent_count"`
		Backend    string `json:"backend"`
	}
	_ = json.NewDecoder(r.Body).Decode(&req)

	res, err := s.store.ExecuteChangeRequest(r.Context(), crID, req.Mode, req.AgentCount, req.Backend)
	if err != nil {
		var unavailErr *db.RunnerUnavailableError
		switch {
		case errors.As(err, &unavailErr):
			s.hub.TriggerWakeup()
			writeJSON(w, http.StatusServiceUnavailable, map[string]any{
				"error":            "cad_runner_unavailable",
				"execution_run_id": unavailErr.ExecutionRunID,
				"message":          "CAD runner unavailable",
			})
		case errors.Is(err, db.ErrNotFound):
			writeJSON(w, http.StatusNotFound, map[string]any{"error": err.Error()})
		default:
			writeJSON(w, http.StatusInternalServerError, map[string]any{"error": err.Error()})
		}
		return
	}
	s.hub.TriggerWakeup()
	writeJSON(w, http.StatusAccepted, res)
}

// handleEventStream serves Server-Sent Events with Last-Event-ID replay from
// PostgreSQL outbox_events so zero acknowledged events are lost on reconnect.
func (s *Server) handleEventStream(w http.ResponseWriter, r *http.Request) {
	flusher, ok := w.(http.Flusher)
	if !ok {
		writeJSON(w, http.StatusInternalServerError, map[string]any{"error": "streaming unsupported"})
		return
	}

	var lastEventID int64 = 0
	if raw := r.Header.Get("Last-Event-ID"); raw != "" {
		if v, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64); err == nil && v >= 0 {
			lastEventID = v
		}
	} else if raw := r.URL.Query().Get("lastEventId"); raw != "" {
		if v, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64); err == nil && v >= 0 {
			lastEventID = v
		}
	} else if r.URL.Query().Get("replay") == "false" {
		lastEventID = -1
	}

	assemblyFilter := r.URL.Query().Get("assemblyId")

	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache, no-transform")
	w.Header().Set("Connection", "keep-alive")
	w.Header().Set("X-Accel-Buffering", "no")

	// Advise browser EventSource to reconnect cleanly after 1500ms if dropped
	fmt.Fprintf(w, "retry: 1500\n: connected\n\n")
	flusher.Flush()

	ch, cancel := s.hub.Subscribe(r.Context(), lastEventID, assemblyFilter)
	defer cancel()

	heartbeat := time.NewTicker(15 * time.Second)
	defer heartbeat.Stop()

	for {
		select {
		case <-r.Context().Done():
			return
		case <-heartbeat.C:
			fmt.Fprintf(w, ": heartbeat %d\n\n", time.Now().Unix())
			flusher.Flush()
		case ev, open := <-ch:
			if !open {
				return
			}
			envelope, _ := json.Marshal(ev)
			fmt.Fprintf(w, "id: %d\nevent: %s\ndata: %s\n\n", ev.ID, ev.EventType, envelope)
			flusher.Flush()
		}
	}
}
