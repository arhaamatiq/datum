package config

import (
	"os"
	"time"
)

type Config struct {
	DatabaseURL      string
	HTTPAddr         string
	GRPCAddr         string
	CADRunnerURL     string
	AuthSecret       string
	CORSOrigin       string
	OutboxPollPeriod time.Duration
}

func Load() Config {
	return Config{
		DatabaseURL:      envOr("DATABASE_URL", "postgres://datum:datum_dev@localhost:55442/datum?sslmode=disable"),
		HTTPAddr:         envOr("EXCHANGE_HTTP_ADDR", ":8090"),
		GRPCAddr:         envOr("EXCHANGE_GRPC_ADDR", ":50061"),
		CADRunnerURL:     envOr("CAD_RUNNER_URL", "http://localhost:8095"),
		AuthSecret:       envOr("AUTH_SECRET", "datum-dev-hmac-secret-2026"),
		CORSOrigin:       envOr("CORS_ORIGIN", "*"),
		OutboxPollPeriod: 250 * time.Millisecond,
	}
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}
