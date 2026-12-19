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

func TestDerivedEnv(t *testing.T) {
	cfg := FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "test"})
	env := strings.Join(cfg.DerivedEnv(), "\n")
	for _, want := range []string{"RG_NAME=rg-mw-test", "SHARED_ACR_NAME=acrmw", "COSMOS_DATABASE=memorywell"} {
		if !strings.Contains(env, want) {
			t.Errorf("derived env missing %q in:\n%s", want, env)
		}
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
