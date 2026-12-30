package teardown

import (
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
)

func sharedIdentityHandler(resourceType string) func(az.Command) (az.Result, bool) {
	return func(cmd az.Command) (az.Result, bool) {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "rg-mw-shared") && strings.Contains(joined, "resource list") {
			return az.Result{Stdout: resourcesJSON([]resourceInfo{{
				Name: "shared-identity", Type: resourceType, Tags: disposableTags("dev"),
			}})}, true
		}
		return az.Result{}, false
	}
}

func TestSharedTeardownRefusesPersistentIdentityInventoryBeforeAnyMutation(t *testing.T) {
	for _, resourceType := range []string{
		"Microsoft.AzureActiveDirectory/ciamDirectories",
		"Microsoft.AzureActiveDirectory/b2cDirectories",
		"Microsoft.AzureActiveDirectory/guestUsages",
	} {
		t.Run(resourceType, func(t *testing.T) {
			opts, buf := newOptions(t, defaultHandler(sharedIdentityHandler(resourceType)))
			opts.Shared = true
			opts.AllowSharedDelete = true
			opts.PurgeVault = true
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d, want 1\n%s", code, buf.String())
			}
			assertNoMutations(t, opts)
			if !strings.Contains(buf.String(), "persistent identity resource") {
				t.Fatalf("output = %q", buf.String())
			}
		})
	}
}

func TestSharedTeardownDryRunRefusesPersistentIdentityAndInventoryFailure(t *testing.T) {
	t.Run("dry run persistent identity", func(t *testing.T) {
		opts, buf := newOptions(t, defaultHandler(sharedIdentityHandler("Microsoft.AzureActiveDirectory/ciamDirectories")))
		opts.Shared = true
		opts.AllowSharedDelete = true
		opts.DryRun = true
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		assertNoMutations(t, opts)
		if !strings.Contains(buf.String(), "persistent identity resource") {
			t.Fatalf("output = %q", buf.String())
		}
	})
	for _, tc := range []struct {
		name string
		cmd  func(az.Command) bool
		res  az.Result
	}{
		{
			name: "shared group metadata failure",
			cmd: func(cmd az.Command) bool {
				joined := strings.Join(cmd.Args, " ")
				return strings.Contains(joined, "rg-mw-shared") && strings.Contains(joined, "group show")
			},
			res: az.Result{ExitCode: 1},
		},
		{
			name: "shared inventory malformed",
			cmd: func(cmd az.Command) bool {
				joined := strings.Join(cmd.Args, " ")
				return strings.Contains(joined, "rg-mw-shared") && strings.Contains(joined, "resource list")
			},
			res: az.Result{Stdout: "{bad"},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
				if tc.cmd(cmd) {
					return tc.res, true
				}
				return az.Result{}, false
			}))
			opts.Shared = true
			opts.AllowSharedDelete = true
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d, want 1", code)
			}
			assertNoMutations(t, opts)
			if !strings.Contains(buf.String(), "refusing teardown") {
				t.Fatalf("output = %q", buf.String())
			}
		})
	}
}
