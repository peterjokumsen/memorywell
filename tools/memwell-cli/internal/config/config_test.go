package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestParseDotEnv(t *testing.T) {
	tests := []struct {
		name string
		in   string
		want map[string]string
	}{
		{name: "empty", in: "", want: map[string]string{}},
		{name: "comments and blanks", in: "# comment\n\n  \n", want: map[string]string{}},
		{name: "plain", in: "A=1\nB=two\n", want: map[string]string{"A": "1", "B": "two"}},
		{name: "export prefix", in: "export A=1\n", want: map[string]string{"A": "1"}},
		{name: "quoted", in: `A="x y"` + "\n" + `B='z'` + "\n", want: map[string]string{"A": "x y", "B": "z"}},
		{name: "spaces around", in: " A = 1 \n", want: map[string]string{"A": "1"}},
		{name: "no equals ignored", in: "NOPE\nA=1\n", want: map[string]string{"A": "1"}},
		{name: "empty value", in: "A=\n", want: map[string]string{"A": ""}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got, err := ParseDotEnv(strings.NewReader(tt.in))
			if err != nil {
				t.Fatalf("ParseDotEnv: %v", err)
			}
			if len(got) != len(tt.want) {
				t.Fatalf("got %v, want %v", got, tt.want)
			}
			for key, want := range tt.want {
				if got[key] != want {
					t.Errorf("%s = %q, want %q", key, got[key], want)
				}
			}
		})
	}
}

func TestFromEnvDerivesNames(t *testing.T) {
	tests := []struct {
		name string
		env  map[string]string
		want Config
	}{
		{
			name: "full",
			env:  map[string]string{"BASE_NAME": "memwell", "ENVIRONMENT": "dev", "LOCATION": "westeurope", "SUBSCRIPTION_ID": "sub"},
			want: Config{
				BaseName:          "memwell",
				Environment:       "dev",
				RGName:            "rg-memwell-dev",
				SharedRGName:      "rg-memwell-shared",
				SharedACRName:     "acrmemwell",
				VaultName:         "kv-memwell-dev",
				CosmosAccountName: "cosmos-memwell-dev",
				FunctionAppName:   "func-memwell-dev",
				CosmosEndpoint:    "https://cosmos-memwell-dev.documents.azure.com:443/",
			},
		},
		{
			name: "default environment",
			env:  map[string]string{"BASE_NAME": "mw"},
			want: Config{
				BaseName:      "mw",
				Environment:   DefaultEnvironment,
				RGName:        "rg-mw-dev",
				SharedRGName:  "rg-mw-shared",
				SharedACRName: "acrmw",
				VaultName:     "kv-mw-dev",
			},
		},
		{
			name: "hyphens stripped from acr",
			env:  map[string]string{"BASE_NAME": "my-app"},
			want: Config{SharedACRName: "acrmyapp"},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := FromEnv("/repo", tt.env)
			if tt.want.BaseName != "" && got.BaseName != tt.want.BaseName {
				t.Errorf("BaseName = %q, want %q", got.BaseName, tt.want.BaseName)
			}
			if tt.want.Environment != "" && got.Environment != tt.want.Environment {
				t.Errorf("Environment = %q, want %q", got.Environment, tt.want.Environment)
			}
			checks := []struct{ name, got, want string }{
				{"RGName", got.RGName, tt.want.RGName},
				{"SharedRGName", got.SharedRGName, tt.want.SharedRGName},
				{"SharedACRName", got.SharedACRName, tt.want.SharedACRName},
				{"VaultName", got.VaultName, tt.want.VaultName},
				{"CosmosAccountName", got.CosmosAccountName, tt.want.CosmosAccountName},
				{"FunctionAppName", got.FunctionAppName, tt.want.FunctionAppName},
				{"CosmosEndpoint", got.CosmosEndpoint, tt.want.CosmosEndpoint},
			}
			for _, check := range checks {
				if check.want != "" && check.got != check.want {
					t.Errorf("%s = %q, want %q", check.name, check.got, check.want)
				}
			}
			if got.CosmosDatabase != DefaultCosmosDatabase {
				t.Errorf("CosmosDatabase = %q", got.CosmosDatabase)
			}
			if got.PostgresConnectionStringKey != PostgresConnectionStringKey {
				t.Errorf("PostgresConnectionStringKey = %q", got.PostgresConnectionStringKey)
			}
		})
	}
}

func TestValidate(t *testing.T) {
	tests := []struct {
		name    string
		cfg     Config
		wantErr string
	}{
		{name: "ok", cfg: Config{BaseName: "mw", SubscriptionID: "sub"}},
		{name: "missing both", cfg: Config{}, wantErr: "BASE_NAME, SUBSCRIPTION_ID"},
		{name: "missing subscription", cfg: Config{BaseName: "mw"}, wantErr: "SUBSCRIPTION_ID"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			err := tt.cfg.Validate()
			if tt.wantErr == "" {
				if err != nil {
					t.Fatalf("unexpected error: %v", err)
				}
				return
			}
			if err == nil || !strings.Contains(err.Error(), tt.wantErr) {
				t.Fatalf("err = %v, want containing %q", err, tt.wantErr)
			}
		})
	}
}

func TestCosmosModeConfig(t *testing.T) {
	defaults := FromEnv("/repo", map[string]string{"BASE_NAME": "mw"})
	if defaults.CosmosMode != DefaultCosmosMode || defaults.CosmosFreeTier || defaults.CosmosSharedThroughput != DefaultCosmosThroughputRU {
		t.Fatalf("defaults = %+v", defaults)
	}
	if err := defaults.ValidateCosmos(); err != nil {
		t.Fatalf("default ValidateCosmos: %v", err)
	}
	tests := []struct {
		name    string
		env     map[string]string
		wantErr string
	}{
		{name: "valid provisioned free tier", env: map[string]string{"COSMOS_MODE": "provisioned", "COSMOS_FREE_TIER": "true", "COSMOS_SHARED_THROUGHPUT": "1000"}},
		{name: "invalid mode", env: map[string]string{"COSMOS_MODE": "magic"}, wantErr: "invalid COSMOS_MODE"},
		{name: "free tier requires provisioned", env: map[string]string{"COSMOS_FREE_TIER": "1"}, wantErr: "requires COSMOS_MODE=provisioned"},
		{name: "throughput below minimum", env: map[string]string{"COSMOS_MODE": "provisioned", "COSMOS_SHARED_THROUGHPUT": "100"}, wantErr: "at least 400"},
		{name: "invalid throughput", env: map[string]string{"COSMOS_MODE": "provisioned", "COSMOS_SHARED_THROUGHPUT": "abc"}, wantErr: "at least 400"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			cfg := FromEnv("/repo", tt.env)
			err := cfg.ValidateCosmos()
			if tt.wantErr == "" {
				if err != nil {
					t.Fatalf("unexpected error: %v", err)
				}
				return
			}
			if err == nil || !strings.Contains(err.Error(), tt.wantErr) {
				t.Fatalf("err = %v, want containing %q", err, tt.wantErr)
			}
		})
	}
}

func TestRegistryConfig(t *testing.T) {
	defaults := FromEnv("/repo", map[string]string{
		"BASE_NAME": "mw", "GITHUB_REPOSITORY": "Owner/Repo", "GHCR_TOKEN": "secret-token",
	})
	if defaults.RegistryMode != DefaultRegistryMode || !defaults.IsGHCR() || DefaultRegistryMode != RegistryModeGHCR {
		t.Fatalf("defaults = %+v", defaults)
	}
	if got := defaults.RegistryLoginServer(); got != "ghcr.io" {
		t.Fatalf("RegistryLoginServer = %q", got)
	}
	if got := defaults.RegistryImagePrefix(); got != "ghcr.io/owner" {
		t.Fatalf("RegistryImagePrefix = %q", got)
	}
	if err := defaults.ValidateRegistry(); err != nil {
		t.Fatalf("default ValidateRegistry: %v", err)
	}

	acr := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "REGISTRY": RegistryModeACR})
	if acr.IsGHCR() || acr.RegistryMode != RegistryModeACR {
		t.Fatalf("acr = %+v", acr)
	}
	if got := acr.RegistryLoginServer(); got != "acrmw.azurecr.io" {
		t.Fatalf("acr RegistryLoginServer = %q", got)
	}
	if got := acr.RegistryImagePrefix(); got != "acrmw.azurecr.io" {
		t.Fatalf("acr RegistryImagePrefix = %q", got)
	}
	if err := acr.ValidateRegistry(); err != nil {
		t.Fatalf("acr ValidateRegistry: %v", err)
	}

	ghcr := FromEnv("/repo", map[string]string{
		"BASE_NAME": "mw", "REGISTRY": "ghcr", "GITHUB_REPOSITORY": "Owner/Repo", "GHCR_TOKEN": "secret-token",
	})
	if !ghcr.IsGHCR() || ghcr.GitHubOwner != "owner" || ghcr.GHCRToken != "secret-token" {
		t.Fatalf("ghcr = %+v", ghcr)
	}
	if got := ghcr.RegistryLoginServer(); got != "ghcr.io" {
		t.Fatalf("ghcr login server = %q", got)
	}
	if got := ghcr.RegistryImagePrefix(); got != "ghcr.io/owner" {
		t.Fatalf("ghcr image prefix = %q", got)
	}
	if err := ghcr.ValidateRegistry(); err != nil {
		t.Fatalf("ghcr ValidateRegistry: %v", err)
	}
	env := strings.Join(ghcr.DerivedEnv(), "\n")
	if strings.Contains(env, "secret-token") {
		t.Fatalf("derived env leaked GHCR token: %s", env)
	}
	if !strings.Contains(env, "REGISTRY=ghcr") || !strings.Contains(env, "GHCR_OWNER=owner") {
		t.Fatalf("derived env missing registry vars: %s", env)
	}
	if alias := FromEnv("/repo", map[string]string{"IMAGE_REGISTRY": "ghcr", "GHCR_OWNER": "Other"}); alias.RegistryImagePrefix() != "ghcr.io/other" {
		t.Fatalf("IMAGE_REGISTRY alias/owner = %+v", alias)
	}

	tests := []struct {
		name    string
		env     map[string]string
		wantErr string
	}{
		{name: "invalid mode", env: map[string]string{"REGISTRY": "magic"}, wantErr: "invalid REGISTRY"},
		{name: "default missing owner", env: map[string]string{"BASE_NAME": "mw"}, wantErr: "GHCR_OWNER or GITHUB_REPOSITORY is required"},
		{name: "missing owner", env: map[string]string{"REGISTRY": "ghcr"}, wantErr: "GHCR_OWNER or GITHUB_REPOSITORY is required"},
		{name: "invalid owner", env: map[string]string{"REGISTRY": "ghcr", "GHCR_OWNER": "bad_owner"}, wantErr: "invalid GHCR owner"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			cfg := FromEnv("/repo", tt.env)
			err := cfg.ValidateRegistry()
			if err == nil || !strings.Contains(err.Error(), tt.wantErr) {
				t.Fatalf("err = %v, want containing %q", err, tt.wantErr)
			}
		})
	}
}

func TestPostgresServerName(t *testing.T) {
	cfg := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "dev"})
	if got := cfg.PostgresServerName(); got != "pg-mw-dev" {
		t.Fatalf("PostgresServerName = %q", got)
	}
}

func TestDerivedEnv(t *testing.T) {
	cfg := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "test"})
	env := strings.Join(cfg.DerivedEnv(), "\n")
	for _, want := range []string{"RG_NAME=rg-mw-test", "SHARED_ACR_NAME=acrmw", "COSMOS_DATABASE=memorywell"} {
		if !strings.Contains(env, want) {
			t.Errorf("derived env missing %q in:\n%s", want, env)
		}
	}
}

func TestExportDerivedEnv(t *testing.T) {
	cfg := FromEnv("/repo", map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "test", "LOCATION": "northeurope", "SUBSCRIPTION_ID": "sub",
	})
	for _, entry := range cfg.DerivedEnv() {
		key, _, _ := strings.Cut(entry, "=")
		t.Setenv(key, "")
	}
	if err := cfg.ExportDerivedEnv(); err != nil {
		t.Fatalf("ExportDerivedEnv: %v", err)
	}
	for _, entry := range cfg.DerivedEnv() {
		key, want, _ := strings.Cut(entry, "=")
		if got := os.Getenv(key); got != want {
			t.Errorf("%s = %q, want %q", key, got, want)
		}
	}
}

func TestValidateResourceGroupNames(t *testing.T) {
	valid := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "dev"})
	tests := []struct {
		name    string
		cfg     Config
		wantErr string
	}{
		{name: "valid", cfg: valid},
		{name: "empty env rg", cfg: Config{SharedRGName: "rg-mw-shared"}, wantErr: "RG_NAME must not be empty"},
		{name: "whitespace shared rg", cfg: Config{RGName: "rg-mw-dev", SharedRGName: "  \t"}, wantErr: "SHARED_RG_NAME must not be empty"},
		{name: "padded rg", cfg: Config{RGName: "rg-mw-dev ", SharedRGName: "rg-mw-shared"}, wantErr: "RG_NAME must not have leading or trailing whitespace"},
		{name: "invalid prefix", cfg: Config{RGName: "mw-dev", SharedRGName: "rg-mw-shared"}, wantErr: "RG_NAME must be a resource group name starting with rg-"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			err := tt.cfg.ValidateResourceGroupNames()
			if tt.wantErr == "" {
				if err != nil {
					t.Fatalf("unexpected error: %v", err)
				}
				return
			}
			if err == nil || !strings.Contains(err.Error(), tt.wantErr) {
				t.Fatalf("err = %v, want containing %q", err, tt.wantErr)
			}
		})
	}
}

func TestProvisionCachePathOverride(t *testing.T) {
	t.Setenv("PROVISION_CACHE_FILE", "/tmp/custom-cache.json")
	cfg := Config{CacheDir: "/tmp/cache"}
	if got := cfg.ProvisionCachePath(); got != "/tmp/custom-cache.json" {
		t.Fatalf("ProvisionCachePath = %q", got)
	}
}

func TestReadDotEnvMissingFile(t *testing.T) {
	values, err := ReadDotEnv(filepath.Join(t.TempDir(), "absent.env"))
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if len(values) != 0 {
		t.Fatalf("expected empty map, got %v", values)
	}
}

func TestReadDotEnvFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), ".env")
	if err := os.WriteFile(path, []byte("A=1\nB=2\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	values, err := ReadDotEnv(path)
	if err != nil {
		t.Fatal(err)
	}
	if values["A"] != "1" || values["B"] != "2" {
		t.Fatalf("got %v", values)
	}
}

func TestLoadReadsDotEnvWithProcessOverride(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, ".env"), []byte("BASE_NAME=fromfile\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("MEMWELL_ROOT", root)
	t.Setenv("BASE_NAME", "fromenv")
	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.BaseName != "fromenv" {
		t.Fatalf("BaseName = %q, want the process environment to win", cfg.BaseName)
	}
	if cfg.Root != root {
		t.Fatalf("Root = %q", cfg.Root)
	}
}

func TestResolveRoot(t *testing.T) {
	t.Run("env override", func(t *testing.T) {
		t.Setenv("MEMWELL_ROOT", "/custom/root")
		if got := ResolveRoot(); got != "/custom/root" {
			t.Fatalf("ResolveRoot = %q", got)
		}
	})
	t.Run("walks up to repository root", func(t *testing.T) {
		t.Setenv("MEMWELL_ROOT", "")
		root := t.TempDir()
		nested := filepath.Join(root, "a", "b")
		if err := os.MkdirAll(nested, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(root, ".git"), []byte("gitdir: x"), 0o644); err != nil {
			t.Fatal(err)
		}
		wd, err := os.Getwd()
		if err != nil {
			t.Fatal(err)
		}
		defer os.Chdir(wd)
		if err := os.Chdir(nested); err != nil {
			t.Fatal(err)
		}
		if got := ResolveRoot(); got != root {
			t.Fatalf("ResolveRoot = %q, want %q", got, root)
		}
	})
	t.Run("falls back to working directory", func(t *testing.T) {
		t.Setenv("MEMWELL_ROOT", "")
		empty := t.TempDir()
		wd, _ := os.Getwd()
		defer os.Chdir(wd)
		if err := os.Chdir(empty); err != nil {
			t.Fatal(err)
		}
		got := ResolveRoot()
		resolvedEmpty, _ := filepath.EvalSymlinks(empty)
		resolvedGot, _ := filepath.EvalSymlinks(got)
		if resolvedGot != resolvedEmpty {
			t.Fatalf("ResolveRoot = %q, want %q", got, empty)
		}
	})
}

func TestEnsureCacheDir(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "nested", "cache")
	cfg := Config{CacheDir: dir}
	if err := cfg.EnsureCacheDir(); err != nil {
		t.Fatalf("EnsureCacheDir: %v", err)
	}
	info, err := os.Stat(dir)
	if err != nil {
		t.Fatal(err)
	}
	if info.Mode().Perm() != 0o700 {
		t.Fatalf("mode = %o", info.Mode().Perm())
	}
	file := filepath.Join(t.TempDir(), "file")
	if err := os.WriteFile(file, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := (Config{CacheDir: file}).EnsureCacheDir(); err == nil {
		t.Fatal("expected an error for a non-directory cache path")
	}
}

func TestPathHelpers(t *testing.T) {
	t.Setenv("PROVISION_CACHE_FILE", "")
	cfg := Config{
		Root: "/repo", CacheDir: "/cache", BaseName: "mw", Environment: "dev", SubscriptionID: "sub",
	}
	tests := map[string]string{
		"provision":  "/cache/memorywell-mw-dev-provision-cache.json",
		"deployment": "/cache/memorywell-mw-dev.deployment",
		"shared":     "/cache/memorywell-mw-shared.deployment",
		"subname":    "/cache/memorywell-subscription-name-sub",
		"outputs":    "/repo/.provision-outputs.json",
		"publish":    "/repo/.publish-cache.json",
	}
	got := map[string]string{
		"provision":  cfg.ProvisionCachePath(),
		"deployment": cfg.DeploymentCachePath(),
		"shared":     cfg.SharedDeploymentCachePath(),
		"subname":    cfg.SubscriptionNameCachePath(),
		"outputs":    cfg.OutputsPath(),
		"publish":    cfg.PublishCachePath(),
	}
	for name, want := range tests {
		if got[name] != want {
			t.Errorf("%s = %q, want %q", name, got[name], want)
		}
	}
}

func TestOutputsUnitAccessors(t *testing.T) {
	outputs := &Outputs{}
	units := []string{"foundation", "databases", "functions", "bff", "containerapp", "shared", "storage"}
	for _, unit := range units {
		outputs.SetUnit(unit, map[string]any{"name": unit})
		if got := outputs.Unit(unit)["name"]; got != unit {
			t.Errorf("Unit(%s) = %v", unit, got)
		}
	}
	if outputs.Unit("unknown") != nil {
		t.Fatal("unknown unit should be nil")
	}
	outputs.SetUnit("unknown", map[string]any{"a": 1})
}
