package teardown

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
)

func stagingTags() map[string]string {
	return map[string]string{
		tagLifecycle:   "protected",
		tagDataClass:   syntheticValue,
		tagEnvironment: "staging",
		tagBaseName:    "mw",
	}
}

func stagingOptions(t *testing.T, groupTags, resourceTags map[string]string, allowlist []string) (Options, *bytes.Buffer) {
	t.Helper()
	base := defaultHandler(nil)
	handler := func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group show"):
			return az.Result{Stdout: tagsJSON(groupTags)}
		case strings.Contains(joined, "resource list"):
			return az.Result{Stdout: resourcesJSON([]resourceInfo{{
				Name: "st-mw-staging", Type: "Microsoft.Storage/storageAccounts", Tags: resourceTags,
			}})}
		}
		return base(cmd)
	}
	opts, buf := newOptions(t, handler)
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	opts.Config.VaultName = "kv-mw-staging"
	opts.AllowedEnvironments = allowlist
	return opts, buf
}

func TestStagingRequiresExplicitAllowlist(t *testing.T) {
	opts, buf := stagingOptions(t, stagingTags(), stagingTags(), []string{"dev"})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "not in the disposable allowlist") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestStagingExplicitAllowlistWithProtectedSyntheticTagsDeletes(t *testing.T) {
	opts, buf := stagingOptions(t, stagingTags(), stagingTags(), []string{"staging"})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	var deleted bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "group delete --name rg-mw-staging") {
			deleted = true
		}
	}
	if !deleted {
		t.Fatalf("staging group not deleted:\n%s", buf.String())
	}
	if !strings.Contains(buf.String(), "explicit allowlist") {
		t.Fatalf("output missing explicit allowlist message:\n%s", buf.String())
	}
}

func TestStagingRefusesDisposableOrFamilyTags(t *testing.T) {
	tests := []struct {
		name         string
		groupTags    map[string]string
		resourceTags map[string]string
	}{
		{
			name:         "disposable group tags",
			groupTags:    disposableTags("staging"),
			resourceTags: stagingTags(),
		},
		{
			name:         "family data class",
			groupTags:    stagingTags(),
			resourceTags: map[string]string{tagLifecycle: "protected", tagDataClass: "family", tagEnvironment: "staging", tagBaseName: "mw"},
		},
		{
			name:         "wrong environment tag",
			groupTags:    stagingTags(),
			resourceTags: map[string]string{tagLifecycle: "protected", tagDataClass: "synthetic", tagEnvironment: "dev", tagBaseName: "mw"},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := stagingOptions(t, tt.groupTags, tt.resourceTags, []string{"staging"})
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d, want 1\n%s", code, buf.String())
			}
			assertNoMutations(t, opts)
		})
	}
}

func TestTeardownRejectsLegacyTestEnvironmentEvenIfAllowlisted(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Config.Environment = "test"
	opts.Config.RGName = "rg-mw-test"
	opts.AllowedEnvironments = []string{"test"}
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "only disposable dev environments are allowed") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestTeardownRejectsUnknownEnvironment(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Config.Environment = "qa"
	opts.Config.RGName = "rg-mw-qa"
	opts.AllowedEnvironments = []string{"qa"}
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "invalid ENVIRONMENT") {
		t.Fatalf("output = %q", buf.String())
	}
}
