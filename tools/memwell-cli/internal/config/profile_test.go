package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestDeploymentProfiles(t *testing.T) {
	tests := []struct {
		name              string
		env               string
		wantName          string
		wantNetwork       bool
		wantLifecycle     string
		wantDataClass     string
		wantDisposable    bool
		wantSynthetic     bool
		wantDisableCosmos bool
		wantLegacy        bool
	}{
		{"dev", "dev", "dev", false, LifecycleDisposable, DataClassSynthetic, true, true, false, false},
		{"dev-test compatibility", "dev-test", "dev", false, LifecycleDisposable, DataClassSynthetic, true, true, false, false},
		{"staging protected", "staging", "staging", true, LifecycleProtected, DataClassSynthetic, false, true, true, false},
		{"legacy test", "test", "test", true, LifecyclePersistent, DataClassFamily, false, false, true, true},
		{"prod", "prod", "prod", true, LifecyclePersistent, DataClassFamily, false, false, true, false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			profile, err := ProfileFor(tt.env)
			if err != nil {
				t.Fatalf("ProfileFor(%q): %v", tt.env, err)
			}
			if profile.Name != tt.wantName ||
				profile.NetworkEnabled != tt.wantNetwork ||
				profile.Lifecycle != tt.wantLifecycle ||
				profile.DataClass != tt.wantDataClass ||
				profile.Disposable != tt.wantDisposable ||
				profile.Synthetic != tt.wantSynthetic ||
				profile.DisableCosmosPublicNetwork != tt.wantDisableCosmos ||
				profile.Legacy != tt.wantLegacy {
				t.Fatalf("ProfileFor(%q) = %+v", tt.env, profile)
			}
		})
	}
	for _, invalid := range []string{"qa", "production", "stg"} {
		if _, err := ProfileFor(invalid); err == nil {
			t.Fatalf("ProfileFor(%q) succeeded, want error", invalid)
		}
	}
}

func TestValidateRejectsUnsupportedEnvironment(t *testing.T) {
	cfg := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "qa", "SUBSCRIPTION_ID": "sub"})
	if err := cfg.Validate(); err == nil || !strings.Contains(err.Error(), "invalid ENVIRONMENT") {
		t.Fatalf("Validate = %v, want invalid ENVIRONMENT", err)
	}
}

func TestDevSyntheticUsersStrictlyDevOnly(t *testing.T) {
	dev := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub", EnableDevSyntheticUsersEnv: "true"})
	if !dev.DevSyntheticUsersEnabled() {
		t.Fatal("explicit dev opt-in should enable synthetic users")
	}
	if err := dev.Validate(); err != nil {
		t.Fatalf("dev Validate: %v", err)
	}
	for _, env := range []string{"staging", "test", "prod"} {
		cfg := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": env, "SUBSCRIPTION_ID": "sub", EnableDevSyntheticUsersEnv: "true"})
		if cfg.DevSyntheticUsersEnabled() {
			t.Fatalf("%s reported synthetic users enabled", env)
		}
		if err := cfg.Validate(); err == nil || !strings.Contains(err.Error(), "allowed only for the dev") {
			t.Fatalf("%s Validate = %v, want dev-only error", env, err)
		}
	}
	defaultOff := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "dev"})
	if defaultOff.DevSyntheticUsersEnabled() {
		t.Fatal("synthetic users must default off")
	}
	if env := strings.Join(defaultOff.DerivedEnv(), "\n"); !strings.Contains(env, "DEPLOYMENT_PROFILE=dev") || !strings.Contains(env, EnableDevSyntheticUsersEnv+"=false") {
		t.Fatalf("derived env missing profile contract:\n%s", env)
	}
}

func TestIsolatedStatePathsAndOverrides(t *testing.T) {
	dev := Config{Root: "/repo", CacheDir: "/cache", BaseName: "mw", Environment: "dev", SubscriptionID: "sub-a"}
	staging := Config{Root: "/repo", CacheDir: "/cache", BaseName: "mw", Environment: "staging", SubscriptionID: "sub-a"}
	if dev.OutputsPath() == staging.OutputsPath() {
		t.Fatal("dev and staging outputs paths must differ")
	}
	if dev.PublishCachePath() == staging.PublishCachePath() {
		t.Fatal("dev and staging publish cache paths must differ")
	}
	if dev.ProvisionCachePath() == staging.ProvisionCachePath() {
		t.Fatal("dev and staging provision cache paths must differ")
	}
	if dev.DeploymentCachePath() == staging.DeploymentCachePath() {
		t.Fatal("dev and staging deployment cache paths must differ")
	}
	otherSub := dev
	otherSub.SubscriptionID = "sub-b"
	if dev.OutputsPath() == otherSub.OutputsPath() || dev.ProvisionCachePath() == otherSub.ProvisionCachePath() {
		t.Fatal("subscriptions must not share state paths")
	}
	if !strings.Contains(dev.OutputsPath(), "sub-a") || !strings.Contains(dev.OutputsPath(), "mw") || !strings.Contains(dev.OutputsPath(), "dev") {
		t.Fatalf("outputs path is not scoped: %s", dev.OutputsPath())
	}

	t.Setenv("PROVISION_OUTPUTS_FILE", "/tmp/custom-outputs.json")
	t.Setenv("PUBLISH_CACHE_FILE", "/tmp/custom-publish.json")
	if dev.OutputsPath() != "/tmp/custom-outputs.json" || dev.IsDefaultOutputsPath("/tmp/custom-outputs.json") {
		t.Fatal("outputs override not honored or misclassified as default")
	}
	if dev.PublishCachePath() != "/tmp/custom-publish.json" {
		t.Fatalf("PublishCachePath = %s", dev.PublishCachePath())
	}
}

func TestSWANameIsEnvironmentScopedAndBounded(t *testing.T) {
	dev := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "dev"})
	staging := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "staging"})
	if dev.SWAName() != "web-mw-dev" || staging.SWAName() != "web-mw-staging" || dev.LegacySWAName() != "web-mw" {
		t.Fatalf("names dev=%q staging=%q legacy=%q", dev.SWAName(), staging.SWAName(), dev.LegacySWAName())
	}
	long := FromEnv("/repo", map[string]string{"BASE_NAME": strings.Repeat("a", 60), "ENVIRONMENT": "staging"})
	if err := long.ValidateDerivedNames(); err == nil || !strings.Contains(err.Error(), "at most 63") {
		t.Fatalf("ValidateDerivedNames(long) = %v", err)
	}
}

func TestOutputsProvenanceValidation(t *testing.T) {
	cfg := FromEnv(t.TempDir(), map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "staging", "SUBSCRIPTION_ID": "sub"})
	outputs := &Outputs{}
	outputs.SetUnit("foundation", map[string]any{"storageAccountName": "st"})
	path := cfg.OutputsPath()
	if err := outputs.Save(path); err != nil {
		t.Fatal(err)
	}
	// A file without provenance is accepted only at the isolated default path
	// for backwards compatibility/tests.
	if _, err := LoadOutputsFor(path, cfg); err != nil {
		t.Fatalf("default path without provenance: %v", err)
	}
	custom := filepath.Join(cfg.Root, "custom-outputs.json")
	if err := outputs.Save(custom); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadOutputsFor(custom, cfg); err == nil || !strings.Contains(err.Error(), "has no provenance") {
		t.Fatalf("custom path without provenance err = %v", err)
	}
	provenance := *ProvenanceFor(cfg)
	wrong := *ProvenanceFor(cfg)
	wrong.Environment = "dev"
	provenance.Environment = "staging"
	outputs.Provenance = &wrong
	if err := outputs.Save(custom); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadOutputsFor(custom, cfg); err == nil || !strings.Contains(err.Error(), "provenance mismatch") {
		t.Fatalf("mismatched provenance err = %v", err)
	}
	outputs.Provenance = &provenance
	if err := outputs.Save(custom); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadOutputsFor(custom, cfg); err != nil {
		t.Fatalf("matching custom provenance: %v", err)
	}
	// Cross-environment consumption of the same file must fail.
	other := cfg
	other.Environment = "dev"
	if _, err := LoadOutputsFor(custom, other); err == nil {
		t.Fatal("cross-environment outputs reuse was allowed")
	}

	legacy := cfg.LegacyOutputsPath()
	if err := os.MkdirAll(filepath.Dir(legacy), 0o755); err != nil {
		t.Fatal(err)
	}
	legacyOutputs := &Outputs{Foundation: map[string]any{"identityId": "old"}}
	if err := legacyOutputs.Save(legacy); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadOutputsFor(legacy, cfg); err == nil || !strings.Contains(err.Error(), "legacy outputs file") {
		t.Fatalf("legacy provenance err = %v", err)
	}
}
