package events

import (
	"context"
	"log"
	"sync"
	"time"

	"github.com/arhaamatiq/datum/services/exchange/internal/db"
	"github.com/arhaamatiq/datum/services/exchange/internal/metrics"
	"github.com/jackc/pgx/v5"
)

// OutboxReader abstracts database access so Hub can be tested with both live
// PostgreSQL and deterministic in-memory unit test doubles.
type OutboxReader interface {
	FetchOutboxSince(ctx context.Context, afterID int64, limit int) ([]db.OutboxEvent, error)
	MaxOutboxID(ctx context.Context) (int64, error)
	MarkOutboxPublished(ctx context.Context, ids []int64) error
	DatabaseURL() string
}

type Subscriber struct {
	id             uint64
	assemblyFilter string
	ch             chan db.OutboxEvent
}

type Hub struct {
	reader     OutboxReader
	metrics    *metrics.Collector
	pollPeriod time.Duration

	mu          sync.RWMutex
	nextSubID   uint64
	subscribers map[uint64]*Subscriber
	lastSeenID  int64
	wakeup      chan struct{}
	listening   bool
}

func NewHub(reader OutboxReader, m *metrics.Collector, pollPeriod time.Duration) *Hub {
	if pollPeriod <= 0 {
		pollPeriod = 250 * time.Millisecond
	}
	return &Hub{
		reader:      reader,
		metrics:     m,
		pollPeriod:  pollPeriod,
		subscribers: make(map[uint64]*Subscriber),
		wakeup:      make(chan struct{}, 1),
	}
}

func (h *Hub) ActiveSubscribers() int64 {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return int64(len(h.subscribers))
}

func (h *Hub) IsListening() bool {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return h.listening
}

// Start runs both the PostgreSQL LISTEN datum_outbox goroutine (if a DB URL is
// configured) and the reliable outbox drain loop until ctx is canceled.
func (h *Hub) Start(ctx context.Context) {
	if maxID, err := h.reader.MaxOutboxID(ctx); err == nil {
		h.mu.Lock()
		if maxID > h.lastSeenID {
			h.lastSeenID = maxID
		}
		h.mu.Unlock()
	}

	if h.reader.DatabaseURL() != "" {
		go h.listenLoop(ctx)
	}
	go h.drainLoop(ctx)
}

func (h *Hub) TriggerWakeup() {
	select {
	case h.wakeup <- struct{}{}:
	default:
	}
}

func (h *Hub) listenLoop(ctx context.Context) {
	backoff := 250 * time.Millisecond
	for {
		if ctx.Err() != nil {
			return
		}
		conn, err := pgx.Connect(ctx, h.reader.DatabaseURL())
		if err != nil {
			h.setListening(false)
			select {
			case <-ctx.Done():
				return
			case <-time.After(backoff):
				if backoff < 5*time.Second {
					backoff *= 2
				}
				continue
			}
		}

		if _, err := conn.Exec(ctx, "LISTEN datum_outbox"); err != nil {
			_ = conn.Close(ctx)
			h.setListening(false)
			continue
		}

		backoff = 250 * time.Millisecond
		h.setListening(true)
		h.TriggerWakeup()

		for {
			_, err := conn.WaitForNotification(ctx)
			if err != nil {
				_ = conn.Close(ctx)
				h.setListening(false)
				break
			}
			h.TriggerWakeup()
		}
	}
}

func (h *Hub) setListening(v bool) {
	h.mu.Lock()
	h.listening = v
	h.mu.Unlock()
}

func (h *Hub) drainLoop(ctx context.Context) {
	ticker := time.NewTicker(h.pollPeriod)
	defer ticker.Stop()

	for {
		select {
		case <-ctx.Done():
			return
		case <-h.wakeup:
			h.DrainOnce(ctx)
		case <-ticker.C:
			h.DrainOnce(ctx)
		}
	}
}

// DrainOnce pulls any newly committed outbox rows and fans them out to live subscribers.
func (h *Hub) DrainOnce(ctx context.Context) int {
	h.mu.RLock()
	since := h.lastSeenID
	h.mu.RUnlock()

	events, err := h.reader.FetchOutboxSince(ctx, since, 200)
	if err != nil {
		if ctx.Err() == nil {
			log.Printf("[hub] outbox poll error: %v", err)
		}
		return 0
	}
	if len(events) == 0 {
		return 0
	}

	ids := make([]int64, 0, len(events))
	var maxID int64 = since
	for _, ev := range events {
		ids = append(ids, ev.ID)
		if ev.ID > maxID {
			maxID = ev.ID
		}
		h.broadcast(ev)
	}

	h.mu.Lock()
	if maxID > h.lastSeenID {
		h.lastSeenID = maxID
	}
	h.mu.Unlock()

	_ = h.reader.MarkOutboxPublished(ctx, ids)
	return len(events)
}

func (h *Hub) broadcast(ev db.OutboxEvent) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	for _, sub := range h.subscribers {
		if sub.assemblyFilter != "" && ev.AggregateID != sub.assemblyFilter {
			continue
		}
		select {
		case sub.ch <- ev:
			if h.metrics != nil {
				h.metrics.IncEventsBroadcast(1)
			}
		default:
			// Slow consumer; client reconnect with Last-Event-ID replays missed rows.
		}
	}
}

// Subscribe registers a live subscriber AND replays all acknowledged outbox
// events with id > lastEventID without gaps or duplicates.
// Passing lastEventID < 0 skips replay and delivers only new live events.
func (h *Hub) Subscribe(ctx context.Context, lastEventID int64, assemblyFilter string) (<-chan db.OutboxEvent, func()) {
	live := make(chan db.OutboxEvent, 256)
	out := make(chan db.OutboxEvent, 256)

	h.mu.Lock()
	h.nextSubID++
	subID := h.nextSubID
	h.subscribers[subID] = &Subscriber{
		id:             subID,
		assemblyFilter: assemblyFilter,
		ch:             live,
	}
	count := int64(len(h.subscribers))
	h.mu.Unlock()

	if h.metrics != nil {
		h.metrics.SetActiveSubscribers(count)
	}

	subCtx, cancel := context.WithCancel(ctx)

	go func() {
		defer close(out)
		defer func() {
			h.mu.Lock()
			delete(h.subscribers, subID)
			remaining := int64(len(h.subscribers))
			h.mu.Unlock()
			if h.metrics != nil {
				h.metrics.SetActiveSubscribers(remaining)
			}
		}()

		var maxDelivered int64 = lastEventID

		// Phase 1: Replay persisted outbox events strictly after lastEventID.
		// Because we registered in h.subscribers BEFORE querying Postgres, any
		// event committed concurrently is buffered in `live` and deduplicated by ID.
		if lastEventID >= 0 {
			cursor := lastEventID
			for {
				batch, err := h.reader.FetchOutboxSince(subCtx, cursor, 200)
				if err != nil || len(batch) == 0 {
					break
				}
				for _, ev := range batch {
					cursor = ev.ID
					if assemblyFilter != "" && ev.AggregateID != assemblyFilter {
						continue
					}
					if ev.ID > maxDelivered {
						select {
						case out <- ev:
							maxDelivered = ev.ID
							if h.metrics != nil {
								h.metrics.IncEventsReplayed(1)
							}
						case <-subCtx.Done():
							return
						}
					}
				}
				if len(batch) < 200 {
					break
				}
			}
		}

		// Phase 2: Stream live events, deduplicating anything already replayed.
		for {
			select {
			case <-subCtx.Done():
				return
			case ev := <-live:
				if lastEventID >= 0 && ev.ID <= maxDelivered {
					continue
				}
				select {
				case out <- ev:
					if ev.ID > maxDelivered {
						maxDelivered = ev.ID
					}
				case <-subCtx.Done():
					return
				}
			}
		}
	}()

	return out, cancel
}
