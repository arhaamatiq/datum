package events

import (
	"context"
	"encoding/json"
	"sync"
	"testing"
	"time"

	"github.com/arhaamatiq/datum/services/exchange/internal/db"
	"github.com/arhaamatiq/datum/services/exchange/internal/metrics"
)

type memOutbox struct {
	mu        sync.Mutex
	events    []db.OutboxEvent
	published map[int64]bool
}

func newMemOutbox() *memOutbox {
	return &memOutbox{published: make(map[int64]bool)}
}

func (m *memOutbox) Append(eventType, aggregateID string, payload any) db.OutboxEvent {
	m.mu.Lock()
	defer m.mu.Unlock()
	raw, _ := json.Marshal(payload)
	ev := db.OutboxEvent{
		ID:          int64(len(m.events) + 1),
		EventType:   eventType,
		AggregateID: aggregateID,
		PayloadJSON: raw,
		CreatedAt:   time.Now().UTC(),
	}
	m.events = append(m.events, ev)
	return ev
}

func (m *memOutbox) FetchOutboxSince(_ context.Context, afterID int64, limit int) ([]db.OutboxEvent, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	out := make([]db.OutboxEvent, 0)
	for _, ev := range m.events {
		if ev.ID > afterID {
			out = append(out, ev)
			if len(out) >= limit {
				break
			}
		}
	}
	return out, nil
}

func (m *memOutbox) MaxOutboxID(_ context.Context) (int64, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if len(m.events) == 0 {
		return 0, nil
	}
	return m.events[len(m.events)-1].ID, nil
}

func (m *memOutbox) MarkOutboxPublished(_ context.Context, ids []int64) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, id := range ids {
		m.published[id] = true
	}
	return nil
}

func (m *memOutbox) DatabaseURL() string { return "" }

func TestHubReplayZeroEventLossOnReconnect(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	outbox := newMemOutbox()
	collector := metrics.New()
	hub := NewHub(outbox, collector, 20*time.Millisecond)

	// Commit 3 initial events before subscriber connects
	outbox.Append("revision.staged", "asm-1", map[string]int{"step": 1})
	outbox.Append("revision.staged", "asm-1", map[string]int{"step": 2})
	outbox.Append("revision.committed", "asm-1", map[string]int{"step": 3})

	hub.Start(ctx)

	// Client 1 receives events 1..3 and disconnects after event 2
	ch1, stop1 := hub.Subscribe(ctx, 0, "asm-1")
	var got1 []int64
	for i := 0; i < 2; i++ {
		select {
		case ev := <-ch1:
			got1 = append(got1, ev.ID)
		case <-time.After(time.Second):
			t.Fatalf("timed out reading initial events, got %v", got1)
		}
	}
	stop1()
	lastSeen := got1[len(got1)-1]
	if lastSeen != 2 {
		t.Fatalf("expected lastSeen=2, got %d", lastSeen)
	}

	// While client is disconnected, events 4 and 5 are committed
	outbox.Append("execution.started", "asm-1", map[string]int{"step": 4})
	outbox.Append("revision.staged", "asm-2", map[string]int{"step": 5}) // different aggregate
	outbox.Append("revision.committed", "asm-1", map[string]int{"step": 6})
	hub.DrainOnce(ctx)

	// Client reconnects with Last-Event-ID = 2; must receive 3, 4, 6 (no 1, 2, or 5)
	// AND then live event 7 without duplicates.
	ch2, stop2 := hub.Subscribe(ctx, lastSeen, "asm-1")
	defer stop2()

	outbox.Append("revision.restored", "asm-1", map[string]int{"step": 7})
	hub.DrainOnce(ctx)

	expected := []int64{3, 4, 6, 7}
	received := make([]int64, 0, len(expected))
	for i := 0; i < len(expected); i++ {
		select {
		case ev := <-ch2:
			received = append(received, ev.ID)
		case <-time.After(time.Second):
			t.Fatalf("timed out waiting for event %d, got %v", expected[i], received)
		}
	}

	for i := range expected {
		if received[i] != expected[i] {
			t.Fatalf("mismatch at index %d: got %v, want %v", i, received, expected)
		}
	}
}
