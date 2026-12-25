package publish

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

func newStagingPublishOptions(t *testing.T, handler func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	opts, buf := newPublishOptions(t, handler)
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	return opts, buf
}

func TestStagingPublishUsesEnvironmentScopedSWANameAndNoInteractiveGrants(t *testing.T) {
	opts, buf := newStagingPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "staticwebapp secrets"):
			return az.Result{Stdout: "token-123\n"}
		case strings.Contains(joined, "staticwebapp show"):
			return az.Result{Stdout: "westeurope\n"}
		}
		return az.Result{}
	})
	t.Setenv("MFE_STORAGE_ACCOUNT", "stmock")
	t.Setenv("PUBLISH_APPS", "web-shell")
	t.Setenv("REMOTES_BASE_URL", "https://cdn.example/remotes")
	shellDist := filepath.Join(opts.Config.Root, "dist", "apps", "web-shell", "browser")
	writeFile(t, filepath.Join(shellDist, "federation.manifest.prod.json"), `{"mfe1":"__REMOTES_BASE_URL__/mfe1"}`)
	outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff-mw-staging"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	var tokenName, linkedName string
	for _, cmd := range opts.Az.(*az.Fake).Captured() {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "staticwebapp secrets") {
			tokenName = cmd.Args[4]
		}
		if strings.Contains(joined, "staticwebapp show") && strings.Contains(joined, "rg-mw-staging") {
			if tokenName == "" {
				tokenName = cmd.Args[3]
			}
		}
	}
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "staticwebapp backends link") {
			linkedName = cmd.Args[4]
		}
		if strings.Contains(joined, "role assignment") || strings.Contains(joined, "signed-in-user") {
			t.Fatalf("staging publish attempted interactive grant: %s", joined)
		}
	}
	if tokenName != "web-mw-staging" || linkedName != "web-mw-staging" {
		t.Fatalf("tokenName=%q linkedName=%q\n%s", tokenName, linkedName, buf.String())
	}
	manifest, err := os.ReadFile(filepath.Join(shellDist, "federation.manifest.json"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(manifest), "https://cdn.example/remotes/mfe1") {
		t.Fatalf("manifest = %s", manifest)
	}
}

func TestDevPublishFallsBackToLegacySWANameWithWarning(t *testing.T) {
	opts, buf := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "staticwebapp secrets"):
			return az.Result{Stdout: "token-123\n"}
		case strings.Contains(joined, "staticwebapp show"):
			if strings.Contains(joined, "web-mw-dev") {
				return az.Result{ExitCode: 1}
			}
			return az.Result{Stdout: "westeurope\n"}
		}
		return az.Result{}
	})
	t.Setenv("PUBLISH_APPS", "web-shell")
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	var tokenName string
	for _, cmd := range opts.Az.(*az.Fake).Captured() {
		if strings.Contains(strings.Join(cmd.Args, " "), "staticwebapp secrets") {
			tokenName = cmd.Args[4]
		}
	}
	if tokenName != "web-mw" {
		t.Fatalf("legacy token lookup name = %q", tokenName)
	}
	if !strings.Contains(buf.String(), "legacy Static Web App name") {
		t.Fatalf("output missing legacy warning:\n%s", buf.String())
	}
}

func TestStagingPublishRequiresStorageAccessWithoutGrants(t *testing.T) {
	opts, buf := newStagingPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "container list") {
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	})
	t.Setenv("MFE_STORAGE_ACCOUNT", "stmock")
	t.Setenv("PUBLISH_APPS", "web-shell")
	if code := PublishWeb(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if !strings.Contains(buf.String(), "interactive grants are disabled") {
		t.Fatalf("output = %q", buf.String())
	}
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if strings.Contains(strings.Join(cmd.Args, " "), "role assignment") {
			t.Fatalf("staging attempted role assignment: %v", cmd.Args)
		}
	}
}

func TestStagingPublishRequiresStorageAccount(t *testing.T) {
	opts, buf := newStagingPublishOptions(t, nil)
	t.Setenv("MFE_STORAGE_ACCOUNT", "")
	t.Setenv("PUBLISH_APPS", "web-shell")
	if code := PublishWeb(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if !strings.Contains(buf.String(), "storage account is required") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestStagingPublishRejectsMissingManifestTemplate(t *testing.T) {
	opts, buf := newStagingPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "staticwebapp secrets"):
			return az.Result{Stdout: "token-123\n"}
		case strings.Contains(joined, "staticwebapp show"):
			return az.Result{Stdout: "westeurope\n"}
		}
		return az.Result{}
	})
	t.Setenv("MFE_STORAGE_ACCOUNT", "stmock")
	t.Setenv("PUBLISH_APPS", "web-shell")
	t.Setenv("REMOTES_BASE_URL", "https://cdn.example/remotes")
	outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff-mw-staging"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if code := PublishWeb(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	if !strings.Contains(buf.String(), "missing web shell federation manifest template") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestDevPublishRejectsUnresolvedManifestPlaceholder(t *testing.T) {
	opts, buf := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "staticwebapp secrets"):
			return az.Result{Stdout: "token-123\n"}
		case strings.Contains(joined, "staticwebapp show"):
			return az.Result{Stdout: "westeurope\n"}
		}
		return az.Result{}
	})
	t.Setenv("PUBLISH_APPS", "web-shell")
	shellDist := filepath.Join(opts.Config.Root, "dist", "apps", "web-shell", "browser")
	writeFile(t, filepath.Join(shellDist, "federation.manifest.prod.json"), `{"mfe1":"__REMOTES_BASE_URL__/mfe1"}`)
	if code := PublishWeb(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	if !strings.Contains(buf.String(), "__REMOTES_BASE_URL__") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestPublishRejectsCrossEnvironmentOutputsProvenance(t *testing.T) {
	opts, buf := newPublishOptions(t, nil)
	opts.OutputsPath = filepath.Join(opts.Config.Root, "custom-outputs.json")
	outputs := &config.Outputs{
		Provenance: &config.Provenance{SubscriptionID: "sub", BaseName: "mw", Environment: "staging", Profile: "staging"},
		BFF:        map[string]any{"functionAppName": "bff-mw-staging"},
	}
	if err := outputs.Save(opts.OutputsPath); err != nil {
		t.Fatal(err)
	}
	if code := PublishBFF(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if !strings.Contains(buf.String(), "provenance mismatch") {
		t.Fatalf("output = %q", buf.String())
	}
}
