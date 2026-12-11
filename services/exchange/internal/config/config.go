package config

import (
	"errors"
	"os"
	"strings"
	"time"
)

const (
	DefaultDevAuthSecret = "datum-dev-hmac-secret-2026"
	DefaultCADRunnerURL  = "http://localhost:8095/api/v1/execute"
)

var ErrMissingAuthSecret = errors.New("DATUM_AUTH_SECRET must be set in production (DATUM_ENV=production or NODE_ENV=production)")

type Config struct {
	DatabaseURL      string
	HTTPAddr         string
	GRPCAddr         string
	CADRunnerURL     string
	AuthSecret       string
	CORSOrigin       string
	OutboxPollPeriod time.Duration
	IsProduction     bool
}

func IsProductionEnv() bool {
	return strings.EqualFold(strings.TrimSpace(os.Getenv("DATUM_ENV")), "production") ||
		strings.EqualFold(strings.TrimSpace(os.Getenv("NODE_ENV")), "production")
}

func Load() (Config, error) {
	isProd := IsProductionEnv()
	authSecret := strings.TrimSpace(os.Getenv("DATUM_AUTH_SECRET"))
	if authSecret == "" {
		authSecret = strings.TrimSpace(os.Getenv("AUTH_SECRET"))
	}
	if authSecret == "" {
		if isProd {
			return Config{}, ErrMissingAuthSecret
		}
		authSecret = DefaultDevAuthSecret
	}

	return Config{
		DatabaseURL:      envOr("DATABASE_URL", "postgres://datum:datum_dev@localhost:55442/datum?sslmode=disable"),
		HTTPAddr:         envOr("EXCHANGE_HTTP_ADDR", ":8090"),
		GRPCAddr:         envOr("EXCHANGE_GRPC_ADDR", ":50061"),
		CADRunnerURL:     envOr("CAD_RUNNER_URL", DefaultCADRunnerURL),
		AuthSecret:       authSecret,
		CORSOrigin:       envOr("CORS_ORIGIN", "*"),
		OutboxPollPeriod: 250 * time.Millisecond,
		IsProduction:     isProd,
	}, nil
}

func envOr(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}
