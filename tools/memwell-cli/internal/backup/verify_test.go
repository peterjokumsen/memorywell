package backup

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func newOptions(t *testing.T, handler func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	root := t.TempDir()
	cfg := config.FromEnv(root, map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub", "ENABLE_POSTGRES": "true",
	})
	return Options{Config: cfg, Log: logger, Az: &az.Fake{Handler: handler}}, buf
}

func writeStorageOutputs(t *testing.T, opts Options) {
	t.Helper()
	outputs := &config.Outputs{Foundation: map[string]any{"storageAccountName": "stmwdev"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
}

func healthyHandler(cmd az.Command) az.Result {
	joined := strings.Join(cmd.Args, " ")
	switch {
	case strings.Contains(joined, "cosmosdb show") && strings.Contains(joined, "backupPolicy"):
		return az.Result{Stdout: `{"type":"Continuous","continuousModeProperties":{"tier":"Continuous7Days"}}`}
	case strings.Contains(joined, "cosmosdb show"):
		return az.Result{Stdout: "cosmos-mw-dev\n"}
	case strings.Contains(joined, "keyvault show"):
		return az.Result{Stdout: `{"softDelete":true,"purgeProtection":true}`}
	case strings.Contains(joined, "flexible-server show") && strings.Contains(joined, "backup"):
		return az.Result{Stdout: `{"backupRetentionDays":7}`}
	case strings.Contains(joined, "flexible-server show"):
		return az.Result{Stdout: "pg-mw-dev\n"}
	case strings.Contains(joined, "blob-service-properties show"):
		return az.Result{Stdout: `{"versioning":true,"delete":{"enabled":true,"days":30},"containerDelete":{"enabled":true,"days":30}}`}
	}
	return az.Result{}
}

func TestRunVerifySkipsDisabledPostgres(t *testing.T) {
	opts, buf := newOptions(t, healthyHandler)
	opts.Config.EnablePostgres = false
	writeStorageOutputs(t, opts)
	if code := RunVerify(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if !strings.Contains(buf.String(), "PostgreSQL backup: skipped (ENABLE_POSTGRES=false).") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunVerifyPasses(t *testing.T) {
	opts, buf := newOptions(t, healthyHandler)
	writeStorageOutputs(t, opts)
	if code := RunVerify(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	for _, want := range []string{
		"Cosmos backup: Continuous (Continuous7Days).",
		"Key Vault protection: soft delete enabled",
		"PostgreSQL backup: 7 day retention.",
		"Storage protection: versioning + soft delete",
		"Backup verification passed.",
	} {
		if !strings.Contains(buf.String(), want) {
			t.Errorf("output missing %q:\n%s", want, buf.String())
		}
	}
}

func TestRunVerifyAcceptsContinuous30DaysAndPeriodic(t *testing.T) {
	for _, body := range []string{
		`{"type":"Continuous","continuousModeProperties":{"tier":"Continuous30Days"}}`,
		`{"type":"Periodic","periodicModeProperties":{"backupIntervalInMinutes":240,"backupRetentionIntervalInHours":168}}`,
	} {
		opts, buf := newOptions(t, func(cmd az.Command) az.Result {
			joined := strings.Join(cmd.Args, " ")
			if strings.Contains(joined, "cosmosdb show") && strings.Contains(joined, "backupPolicy") {
				return az.Result{Stdout: body}
			}
			return healthyHandler(cmd)
		})
		writeStorageOutputs(t, opts)
		if code := RunVerify(context.Background(), opts); code != 0 {
			t.Fatalf("body %s failed:\n%s", body, buf.String())
		}
	}
}

func TestRunVerifySkipsUnprovisionedResources(t *testing.T) {
	opts, buf := newOptions(t, func(az.Command) az.Result { return az.Result{ExitCode: 1} })
	if code := RunVerify(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"Cosmos backup: skipped",
		"Key Vault protection: skipped",
		"PostgreSQL backup: skipped",
		"Storage protection: skipped",
		"Skipped (not yet provisioned): 4",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func TestRunVerifyFailsUnsafeSettings(t *testing.T) {
	tests := []struct {
		name    string
		mutate  func(*Options)
		handler func(az.Command) az.Result
		want    string
	}{
		{
			name: "unsupported cosmos tier",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "backupPolicy") {
					return az.Result{Stdout: `{"type":"Continuous","continuousModeProperties":{"tier":"Invalid"}}`}
				}
				return healthyHandler(cmd)
			},
			want: "unsupported or missing tier",
		},
		{
			name: "periodic retention too short",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "backupPolicy") {
					return az.Result{Stdout: `{"type":"Periodic","periodicModeProperties":{"backupRetentionIntervalInHours":24}}`}
				}
				return healthyHandler(cmd)
			},
			want: "at least 168 hours",
		},
		{
			name: "malformed cosmos policy",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "backupPolicy") {
					return az.Result{Stdout: "{bad"}
				}
				return healthyHandler(cmd)
			},
			want: "could not parse backupPolicy",
		},
		{
			name: "key vault soft delete disabled",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "keyvault show") {
					return az.Result{Stdout: `{"softDelete":false,"purgeProtection":true}`}
				}
				return healthyHandler(cmd)
			},
			want: "soft delete is disabled",
		},
		{
			name: "prod key vault purge protection missing",
			mutate: func(o *Options) {
				o.Config.Environment = "prod"
				o.Config.RGName = "rg-mw-prod"
				o.Config.VaultName = "kv-mw-prod"
			},
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "keyvault show") {
					return az.Result{Stdout: `{"softDelete":true,"purgeProtection":false}`}
				}
				return healthyHandler(cmd)
			},
			want: "purge protection must be enabled in prod",
		},
		{
			name: "postgres retention too short",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "flexible-server show") && strings.Contains(strings.Join(cmd.Args, " "), "backup") {
					return az.Result{Stdout: `{"backupRetentionDays":1}`}
				}
				return healthyHandler(cmd)
			},
			want: "below the 7-day minimum",
		},
		{
			name: "storage versioning disabled",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "blob-service-properties show") {
					return az.Result{Stdout: `{"versioning":false,"delete":{"enabled":true,"days":30},"containerDelete":{"enabled":true,"days":30}}`}
				}
				return healthyHandler(cmd)
			},
			want: "blob versioning is disabled",
		},
		{
			name: "storage soft delete disabled",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "blob-service-properties show") {
					return az.Result{Stdout: `{"versioning":true,"delete":{"enabled":false,"days":0},"containerDelete":{"enabled":true,"days":30}}`}
				}
				return healthyHandler(cmd)
			},
			want: "blob soft delete is disabled",
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := newOptions(t, tt.handler)
			writeStorageOutputs(t, opts)
			if tt.mutate != nil {
				tt.mutate(&opts)
			}
			if code := RunVerify(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d\n%s", code, buf.String())
			}
			if !strings.Contains(buf.String(), tt.want) {
				t.Fatalf("output missing %q:\n%s", tt.want, buf.String())
			}
		})
	}
}

func TestRunVerifyPostgresReadFailure(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "flexible-server show") && strings.Contains(joined, "backup") {
			return az.Result{ExitCode: 1}
		}
		return healthyHandler(cmd)
	})
	writeStorageOutputs(t, opts)
	if code := RunVerify(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "could not read backup configuration") {
		t.Fatalf("output = %q", buf.String())
	}
}
