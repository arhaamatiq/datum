package metrics

import (
	"fmt"
	"net/http"
	"sort"
	"sync"
	"sync/atomic"
	"time"
)

type Collector struct {
	mu                  sync.RWMutex
	httpRequests        map[string]uint64
	httpLatencySumMs    map[string]float64
	httpLatencyCount    map[string]uint64
	activeSubscribers   atomic.Int64
	eventsBroadcast     atomic.Uint64
	eventsReplayed      atomic.Uint64
	commitSuccesses     atomic.Uint64
	commitConflicts     atomic.Uint64
	restoreSuccesses    atomic.Uint64
	grpcRequests        atomic.Uint64
	startedAt           time.Time
}

func New() *Collector {
	return &Collector{
		httpRequests:     make(map[string]uint64),
		httpLatencySumMs: make(map[string]float64),
		httpLatencyCount: make(map[string]uint64),
		startedAt:        time.Now(),
	}
}

func (c *Collector) ObserveHTTP(method, route string, status int, dur time.Duration) {
	key := fmt.Sprintf(`method="%s",route="%s",status="%d"`, method, route, status)
	latKey := fmt.Sprintf(`method="%s",route="%s"`, method, route)
	c.mu.Lock()
	c.httpRequests[key]++
	c.httpLatencySumMs[latKey] += float64(dur.Microseconds()) / 1000.0
	c.httpLatencyCount[latKey]++
	c.mu.Unlock()
}

func (c *Collector) SetActiveSubscribers(n int64) { c.activeSubscribers.Store(n) }
func (c *Collector) IncEventsBroadcast(n uint64)  { c.eventsBroadcast.Add(n) }
func (c *Collector) IncEventsReplayed(n uint64)   { c.eventsReplayed.Add(n) }
func (c *Collector) IncCommitSuccess()            { c.commitSuccesses.Add(1) }
func (c *Collector) IncCommitConflict()           { c.commitConflicts.Add(1) }
func (c *Collector) IncRestoreSuccess()           { c.restoreSuccesses.Add(1) }
func (c *Collector) IncGRPCRequest()              { c.grpcRequests.Add(1) }

func (c *Collector) ServeHTTP(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")

	c.mu.RLock()
	reqKeys := make([]string, 0, len(c.httpRequests))
	for k := range c.httpRequests {
		reqKeys = append(reqKeys, k)
	}
	sort.Strings(reqKeys)

	latKeys := make([]string, 0, len(c.httpLatencyCount))
	for k := range c.httpLatencyCount {
		latKeys = append(latKeys, k)
	}
	sort.Strings(latKeys)

	fmt.Fprintln(w, "# HELP datum_exchange_uptime_seconds Exchange service uptime in seconds.")
	fmt.Fprintln(w, "# TYPE datum_exchange_uptime_seconds gauge")
	fmt.Fprintf(w, "datum_exchange_uptime_seconds %.3f\n", time.Since(c.startedAt).Seconds())

	fmt.Fprintln(w, "# HELP datum_exchange_sse_subscribers Active SSE & gRPC event stream subscribers.")
	fmt.Fprintln(w, "# TYPE datum_exchange_sse_subscribers gauge")
	fmt.Fprintf(w, "datum_exchange_sse_subscribers %d\n", c.activeSubscribers.Load())

	fmt.Fprintln(w, "# HELP datum_exchange_outbox_events_broadcast_total Outbox events delivered to live subscribers.")
	fmt.Fprintln(w, "# TYPE datum_exchange_outbox_events_broadcast_total counter")
	fmt.Fprintf(w, "datum_exchange_outbox_events_broadcast_total %d\n", c.eventsBroadcast.Load())

	fmt.Fprintln(w, "# HELP datum_exchange_outbox_events_replayed_total Outbox events replayed on Last-Event-ID reconnect.")
	fmt.Fprintln(w, "# TYPE datum_exchange_outbox_events_replayed_total counter")
	fmt.Fprintf(w, "datum_exchange_outbox_events_replayed_total %d\n", c.eventsReplayed.Load())

	fmt.Fprintln(w, "# HELP datum_exchange_revision_commits_total Atomic revision commits completed.")
	fmt.Fprintln(w, "# TYPE datum_exchange_revision_commits_total counter")
	fmt.Fprintf(w, "datum_exchange_revision_commits_total %d\n", c.commitSuccesses.Load())

	fmt.Fprintln(w, "# HELP datum_exchange_revision_commit_conflicts_total Optimistic concurrency version conflicts rejected (409).")
	fmt.Fprintln(w, "# TYPE datum_exchange_revision_commit_conflicts_total counter")
	fmt.Fprintf(w, "datum_exchange_revision_commit_conflicts_total %d\n", c.commitConflicts.Load())

	fmt.Fprintln(w, "# HELP datum_exchange_revision_restores_total Atomic revision restores completed.")
	fmt.Fprintln(w, "# TYPE datum_exchange_revision_restores_total counter")
	fmt.Fprintf(w, "datum_exchange_revision_restores_total %d\n", c.restoreSuccesses.Load())

	fmt.Fprintln(w, "# HELP datum_exchange_grpc_requests_total Total gRPC requests handled.")
	fmt.Fprintln(w, "# TYPE datum_exchange_grpc_requests_total counter")
	fmt.Fprintf(w, "datum_exchange_grpc_requests_total %d\n", c.grpcRequests.Load())

	fmt.Fprintln(w, "# HELP datum_exchange_http_requests_total Total HTTP requests handled.")
	fmt.Fprintln(w, "# TYPE datum_exchange_http_requests_total counter")
	for _, k := range reqKeys {
		fmt.Fprintf(w, "datum_exchange_http_requests_total{%s} %d\n", k, c.httpRequests[k])
	}

	fmt.Fprintln(w, "# HELP datum_exchange_http_duration_ms_sum Sum of HTTP handler durations in ms.")
	fmt.Fprintln(w, "# TYPE datum_exchange_http_duration_ms_sum counter")
	for _, k := range latKeys {
		fmt.Fprintf(w, "datum_exchange_http_duration_ms_sum{%s} %.3f\n", k, c.httpLatencySumMs[k])
	}

	fmt.Fprintln(w, "# HELP datum_exchange_http_duration_ms_count Count of timed HTTP requests.")
	fmt.Fprintln(w, "# TYPE datum_exchange_http_duration_ms_count counter")
	for _, k := range latKeys {
		fmt.Fprintf(w, "datum_exchange_http_duration_ms_count{%s} %d\n", k, c.httpLatencyCount[k])
	}
	c.mu.RUnlock()
}
