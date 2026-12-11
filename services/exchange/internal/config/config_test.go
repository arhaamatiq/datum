package config

import (
	"errors"
	"testing"
)

func TestLoadDevDefaults(t *testing.T) {
	t.Setenv("DATUM_ENV", "development")
	t.Setenv("NODE_ENV", "development")
	t.Setenv("DATUM_AUTH_SECRET", "")
	t.Setenv("AUTH_SECRET", "")
	t.Setenv("CAD_RUNNER_URL", "")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("expected dev config load to succeed, got %v", err)
	}
	if cfg.IsProduction {
		t.Fatalf("expected IsProduction=false in dev")
	}
	if cfg.AuthSecret != DefaultDevAuthSecret {
		t.Fatalf("expected dev default auth secret, got %q", cfg.AuthSecret)
	}
	if cfg.CADRunnerURL != DefaultCADRunnerURL {
		t.Fatalf("expected default CAD runner URL %q, got %q", DefaultCADRunnerURL, cfg.CADRunnerURL)
	}
}

func TestLoadFailsClosedInProductionWithoutSecret(t *testing.T) {
	for _, envVar := range []string{"DATUM_ENV", "NODE_ENV"} {
		t.Run(envVar+"=production", func(t *testing.T) {
			t.Setenv("DATUM_ENV", "")
			t.Setenv("NODE_ENV", "")
			t.Setenv(envVar, "production")
			t.Setenv("DATUM_AUTH_SECRET", "")
			t.Setenv("AUTH_SECRET", "")

			_, err := Load()
			if !errors.Is(err, ErrMissingAuthSecret) {
				t.Fatalf("expected ErrMissingAuthSecret when %s=production and secret unset, got %v", envVar, err)
			}
		})
	}
}

func TestLoadProductionSucceedsWithDatumAuthSecret(t *testing.T) {
	t.Setenv("DATUM_ENV", "production")
	t.Setenv("NODE_ENV", "production")
	t.Setenv("DATUM_AUTH_SECRET", "prod-hmac-secret-value")
	t.Setenv("AUTH_SECRET", "")

	cfg, err := Load()
	if err != nil {
		t.Fatalf("expected production config with DATUM_AUTH_SECRET to succeed, got %v", err)
	}
	if !cfg.IsProduction {
		t.Fatalf("expected IsProduction=true")
	}
	if cfg.AuthSecret != "prod-hmac-secret-value" {
		t.Fatalf("unexpected AuthSecret: %q", cfg.AuthSecret)
	}
}
