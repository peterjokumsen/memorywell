package main

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestHasFlag(t *testing.T) {
	tests := []struct {
		args []string
		flag string
		want bool
	}{
		{[]string{"provision", "--dry-run"}, "--dry-run", true},
		{[]string{"-y", "publish"}, "-y", true},
		{[]string{"publish"}, "--yes", false},
		{nil, "--ci", false},
	}
	for _, tt := range tests {
		if got := hasFlag(tt.args, tt.flag); got != tt.want {
			t.Errorf("hasFlag(%v, %q) = %t, want %t", tt.args, tt.flag, got, tt.want)
		}
	}
}

func TestRunHelpAndVersion(t *testing.T) {
	tests := []struct {
		args []string
		want string
	}{
		{[]string{"version"}, "dev"},
		{[]string{"--version"}, "dev"},
		{[]string{"--help"}, "memwell - MemoryWell automation CLI"},
		{[]string{"help"}, "memwell - MemoryWell automation CLI"},
		{nil, "memwell - MemoryWell automation CLI"},
	}
	for _, tt := range tests {
		stdout, stderr := &bytes.Buffer{}, &bytes.Buffer{}
		if code := run(tt.args, stdout, stderr, strings.NewReader("")); code != 0 {
			t.Fatalf("args %v: code = %d, stderr = %s", tt.args, code, stderr.String())
		}
		if !strings.Contains(stdout.String(), tt.want) {
			t.Errorf("args %v: stdout = %q, want %q", tt.args, stdout.String(), tt.want)
		}
	}
}

func TestRunUnknownCommand(t *testing.T) {
	stdout, stderr := &bytes.Buffer{}, &bytes.Buffer{}
	if code := run([]string{"nope"}, stdout, stderr, strings.NewReader("")); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "Unknown command: nope") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestRunExportsDerivedEnv(t *testing.T) {
	root := t.TempDir()
	dotEnv := "BASE_NAME=mw\nENVIRONMENT=dev\nLOCATION=westeurope\nSUBSCRIPTION_ID=sub\nENTRA_TENANT_ID=11111111-1111-1111-1111-111111111111\n"
	if err := os.WriteFile(filepath.Join(root, ".env"), []byte(dotEnv), 0o600); err != nil {
		t.Fatal(err)
	}
	keys := []string{
		"BASE_NAME", "ENVIRONMENT", "LOCATION", "SUBSCRIPTION_ID", "ENTRA_TENANT_ID", "RG_NAME",
		"SHARED_RG_NAME", "VAULT_NAME", "COSMOS_ACCOUNT_NAME",
		"COSMOS_DATABASE", "COSMOS_ENDPOINT", "COSMOS_MODE",
	}
	for _, key := range keys {
		old, existed := os.LookupEnv(key)
		if err := os.Unsetenv(key); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			if existed {
				_ = os.Setenv(key, old)
			} else {
				_ = os.Unsetenv(key)
			}
		})
	}
	t.Setenv("MEMWELL_ROOT", root)
	stdout, stderr := &bytes.Buffer{}, &bytes.Buffer{}
	if code := run([]string{"version"}, stdout, stderr, strings.NewReader("")); code != 0 {
		t.Fatalf("code = %d, stderr = %s", code, stderr.String())
	}
	if got := os.Getenv("SHARED_RG_NAME"); got != "rg-mw-shared" {
		t.Fatalf("SHARED_RG_NAME = %q, want rg-mw-shared", got)
	}
	if got := os.Getenv("RG_NAME"); got != "rg-mw-dev" {
		t.Fatalf("RG_NAME = %q, want rg-mw-dev", got)
	}
	if got := os.Getenv("LOCATION"); got != "westeurope" {
		t.Fatalf("LOCATION = %q, want westeurope", got)
	}
	if got := os.Getenv("ENTRA_TENANT_ID"); got != "11111111-1111-1111-1111-111111111111" {
		t.Fatalf("ENTRA_TENANT_ID = %q, want .env value", got)
	}
}
