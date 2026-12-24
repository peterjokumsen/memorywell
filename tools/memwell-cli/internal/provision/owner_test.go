package provision

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func TestValidateEnvArgsOwnerFlags(t *testing.T) {
	tests := []struct {
		name     string
		provider string
		userID   string
		mode     string
		only     string
		want     int
	}{
		{"valid full deployment", "aad", "user-1", "all", "", 0},
		{"missing user id", "aad", "", "all", "", 1},
		{"missing provider", "", "user-1", "all", "", 1},
		{"partial flag pair", "aad", "user-1", "all", "databases", 1},
		{"databases mode", "aad", "user-1", "databases", "", 1},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, _, _ := newProvisionOptions(t)
			opts.Action = "create"
			opts.DeploymentMode = "all"
			opts.OwnerProvider = ""
			opts.OwnerUserID = ""
			if tt.mode == "databases" {
				opts.DeploymentMode = "databases"
			}
			opts.Only = tt.only
			opts.OwnerProvider = tt.provider
			opts.OwnerUserID = tt.userID
			if code := validateEnvArgs(opts); code != tt.want {
				t.Fatalf("code = %d, want %d", code, tt.want)
			}
		})
	}
}

func TestProvisionEnvRunsOwnerBootstrapAfterDeployment(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true
	opts.OwnerProvider = "aad"
	opts.OwnerUserID = "user-1"
	calls := 0
	var gotProvider, gotUserID string
	opts.OwnerRunner = func(_ context.Context, cfg config.Config, _ *log.Logger, provider, userID string) int {
		calls++
		gotProvider = provider
		gotUserID = userID
		if cfg.BaseName != "mw" {
			t.Fatalf("config base = %q", cfg.BaseName)
		}
		return 0
	}

	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if calls != 1 || gotProvider != "aad" || gotUserID != "user-1" {
		t.Fatalf("owner runner calls=%d provider=%q user=%q", calls, gotProvider, gotUserID)
	}
	if !strings.Contains(buf.String(), "Bootstrap initial owner") {
		t.Fatalf("output missing owner phase:\n%s", buf.String())
	}
	if strings.Contains(buf.String(), "Initial owner is not configured") {
		t.Fatalf("unexpected missing-owner warning:\n%s", buf.String())
	}
}

func TestProvisionEnvOwnerFailureFailsProvisioning(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true
	opts.OwnerProvider = "aad"
	opts.OwnerUserID = "user-1"
	opts.OwnerRunner = func(context.Context, config.Config, *log.Logger, string, string) int { return 1 }

	if code := ProvisionEnv(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if !strings.Contains(buf.String(), "owner bootstrap failed") {
		t.Fatalf("output = %s", buf.String())
	}
}

func TestProvisionEnvWarnsWhenOwnerUnconfigured(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true

	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if !strings.Contains(buf.String(), "Initial owner is not configured") ||
		!strings.Contains(buf.String(), "memwell owner bootstrap") {
		t.Fatalf("missing actionable warning:\n%s", buf.String())
	}
}

func TestProvisionOwnerSkipsNonMutatingModes(t *testing.T) {
	tests := []struct {
		name   string
		mutate func(*Options, *bytes.Buffer)
	}{
		{
			name: "what-if",
			mutate: func(opts *Options, _ *bytes.Buffer) {
				opts.Action = "what-if"
			},
		},
		{
			name: "bicep-only",
			mutate: func(opts *Options, _ *bytes.Buffer) {
				opts.BicepOnly = true
			},
		},
		{
			name: "dry-run",
			mutate: func(opts *Options, buf *bytes.Buffer) {
				logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
				logger.SetDryRun(true)
				opts.Log = logger
			},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf, _ := newProvisionOptions(t)
			opts.OwnerProvider = "aad"
			opts.OwnerUserID = "user-1"
			tt.mutate(&opts, buf)
			called := false
			opts.OwnerRunner = func(context.Context, config.Config, *log.Logger, string, string) int {
				called = true
				return 0
			}
			if code := ProvisionOwner(context.Background(), opts); code != 0 {
				t.Fatalf("code = %d\n%s", code, buf.String())
			}
			if called {
				t.Fatal("owner runner should not be called in non-mutating mode")
			}
			if !strings.Contains(buf.String(), "Skipping initial-owner bootstrap") {
				t.Fatalf("output = %s", buf.String())
			}
		})
	}
}
