package grpcapi

import (
	"context"
	"net"
	"os"
	"testing"
	"time"

	"github.com/arhaamatiq/datum/services/exchange/internal/db"
	"github.com/arhaamatiq/datum/services/exchange/internal/events"
	"github.com/arhaamatiq/datum/services/exchange/internal/metrics"
	exchangepb "github.com/arhaamatiq/datum/services/exchange/proto"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
)

func TestGRPCRoundTripWireCompatibleProto(t *testing.T) {
	dbURL := os.Getenv("DATABASE_URL")
	if dbURL == "" {
		dbURL = "postgres://datum:datum_dev@localhost:55442/datum?sslmode=disable"
	}

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

	store, err := db.NewStore(ctx, dbURL, "")
	if err != nil {
		t.Skipf("postgres unavailable: %v", err)
	}
	defer store.Close()

	collector := metrics.New()
	hub := events.NewHub(store, collector, 50*time.Millisecond)
	hub.Start(ctx)

	lis, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen: %v", err)
	}
	grpcSrv := grpc.NewServer()
	exchangepb.RegisterExchangeServiceServer(grpcSrv, NewServer(store, hub, collector))
	go func() { _ = grpcSrv.Serve(lis) }()
	defer grpcSrv.GracefulStop()

	conn, err := grpc.NewClient(lis.Addr().String(), grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		t.Fatalf("dial grpc: %v", err)
	}
	defer conn.Close()

	client := exchangepb.NewExchangeServiceClient(conn)

	// 1. Health RPC
	hResp, err := client.Health(ctx, &exchangepb.HealthRequest{})
	if err != nil {
		t.Fatalf("Health RPC failed: %v", err)
	}
	if hResp.GetStatus() != "ok" || !hResp.GetDatabaseOk() {
		t.Fatalf("unexpected Health response: status=%s db=%v", hResp.GetStatus(), hResp.GetDatabaseOk())
	}

	// 2. ListAssemblies RPC
	lResp, err := client.ListAssemblies(ctx, exchangepb.NewListAssembliesRequest(20, "active"))
	if err != nil {
		t.Fatalf("ListAssemblies RPC failed: %v", err)
	}
	items := lResp.GetAssemblies()
	if len(items) == 0 {
		t.Fatalf("expected active assemblies via gRPC, got 0")
	}

	var batteryID string
	for _, a := range items {
		if a.Slug == "battery-pack-enclosure" {
			batteryID = a.Id
			break
		}
	}
	if batteryID == "" {
		t.Fatalf("battery-pack-enclosure not returned by ListAssemblies RPC")
	}

	// 3. GetComponentImpact RPC (recursive CTE over protobuf wire)
	impResp, err := client.GetComponentImpact(ctx, exchangepb.NewImpactRequest(batteryID, "lower_tray"))
	if err != nil {
		t.Fatalf("GetComponentImpact RPC failed: %v", err)
	}
	nodes := impResp.GetImpacted()
	if len(nodes) < 5 {
		t.Fatalf("expected >=5 impacted nodes via gRPC, got %d", len(nodes))
	}

	// 4. Server-streaming StreamEvents RPC replaying from ID 0
	streamCtx, streamCancel := context.WithTimeout(ctx, 2*time.Second)
	defer streamCancel()
	stream, err := client.StreamEvents(streamCtx, exchangepb.NewStreamEventsRequest(0, batteryID))
	if err != nil {
		t.Fatalf("StreamEvents RPC failed: %v", err)
	}
	ev, err := stream.Recv()
	if err != nil {
		t.Fatalf("StreamEvents Recv failed: %v", err)
	}
	if ev.GetId() <= 0 || ev.GetAggregateId() != batteryID {
		t.Fatalf("unexpected streamed event: id=%d agg=%s type=%s", ev.GetId(), ev.GetAggregateId(), ev.GetEventType())
	}
}
