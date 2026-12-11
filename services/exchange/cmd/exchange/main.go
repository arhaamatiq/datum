package main

import (
	"context"
	"errors"
	"log"
	"net"
	"net/http"
	"os/signal"
	"syscall"
	"time"

	"github.com/arhaamatiq/datum/services/exchange/internal/config"
	"github.com/arhaamatiq/datum/services/exchange/internal/db"
	"github.com/arhaamatiq/datum/services/exchange/internal/events"
	"github.com/arhaamatiq/datum/services/exchange/internal/grpcapi"
	"github.com/arhaamatiq/datum/services/exchange/internal/httpapi"
	"github.com/arhaamatiq/datum/services/exchange/internal/metrics"
	exchangepb "github.com/arhaamatiq/datum/services/exchange/proto"
	"google.golang.org/grpc"
)

func main() {
	cfg, err := config.Load()
	if err != nil {
		log.Fatalf("[exchange] configuration error: %v", err)
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	store, err := db.NewStore(ctx, cfg.DatabaseURL, cfg.CADRunnerURL)
	if err != nil {
		log.Fatalf("[exchange] failed to initialize postgres store: %v", err)
	}
	defer store.Close()

	collector := metrics.New()
	hub := events.NewHub(store, collector, cfg.OutboxPollPeriod)
	hub.Start(ctx)

	httpSrv := httpapi.NewServer(store, hub, collector, cfg.AuthSecret, cfg.CORSOrigin)
	srv := &http.Server{
		Addr:              cfg.HTTPAddr,
		Handler:           httpSrv.Handler(),
		ReadHeaderTimeout: 10 * time.Second,
	}

	grpcSrv := grpc.NewServer()
	exchangepb.RegisterExchangeServiceServer(grpcSrv, grpcapi.NewServer(store, hub, collector))

	grpcLis, err := net.Listen("tcp", cfg.GRPCAddr)
	if err != nil {
		log.Fatalf("[exchange] failed to listen gRPC on %s: %v", cfg.GRPCAddr, err)
	}

	errCh := make(chan error, 2)
	go func() {
		log.Printf("[exchange] HTTP + SSE server listening on %s", cfg.HTTPAddr)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			errCh <- err
		}
	}()

	go func() {
		log.Printf("[exchange] gRPC server listening on %s", cfg.GRPCAddr)
		if err := grpcSrv.Serve(grpcLis); err != nil {
			errCh <- err
		}
	}()

	select {
	case <-ctx.Done():
		log.Println("[exchange] shutdown signal received")
	case err := <-errCh:
		log.Printf("[exchange] server error: %v", err)
	}

	shutCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(shutCtx)
	grpcSrv.GracefulStop()
	log.Println("[exchange] stopped cleanly")
}
