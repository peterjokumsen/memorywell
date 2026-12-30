package cli

import (
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
)

func TestIdentityYesAndCINeverAuthorizeMutations(t *testing.T) {
	t.Setenv("ENTRA_TENANT_ID", "11111111-1111-1111-1111-111111111111")
	for _, args := range [][]string{
		{"identity", "bootstrap", "--yes"},
		{"identity", "bootstrap", "--non-interactive"},
		{"--ci", "identity", "bootstrap"},
	} {
		rc, _, stderr := newRunContext(t)
		if code := Run(context.Background(), rc, args); code != 1 {
			t.Fatalf("args %v: code = %d, want 1", args, code)
		}
		if !strings.Contains(stderr.String(), "--authorize") {
			t.Fatalf("args %v: missing --authorize guidance: %s", args, stderr.String())
		}
		fake := rc.Az.(*az.Fake)
		if len(fake.Ran()) != 0 || len(fake.Captured()) != 0 {
			t.Fatalf("args %v touched Azure CLI without explicit authorization", args)
		}
	}
}

func TestProvisionBootstrapRequiresExplicitAdminConsentAndReconcile(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	code := Run(context.Background(), rc, []string{
		"provision", "all", "--action", "create",
		"--bootstrap-identity", "--reconcile-identity", "--yes", "--skip-preflight",
	})
	if code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if !strings.Contains(stderr.String(), "--admin-consent") {
		t.Fatalf("missing admin-consent guidance: %s", stderr.String())
	}
	fake := rc.Az.(*az.Fake)
	if len(fake.Ran()) != 0 || len(fake.Captured()) != 0 {
		t.Fatalf("unauthorized bootstrap touched Azure CLI")
	}
}
