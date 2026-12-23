package config

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestOutputsRoundTrip(t *testing.T) {
	path := filepath.Join(t.TempDir(), ".provision-outputs.json")
	outputs := &Outputs{}
	outputs.SetUnit("foundation", map[string]any{"identityPrincipalId": "principal", "storageAccountName": "st"})
	outputs.SetUnit("eventgrid", map[string]any{"eventGridDomainEndpoint": "https://evg.example/api/events"})
	outputs.SetUnit("shared", map[string]any{"registryName": "acr", "loginServer": "acr.azurecr.io"})
	if err := outputs.Save(path); err != nil {
		t.Fatalf("Save: %v", err)
	}

	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasSuffix(string(data), "}\n") || !strings.Contains(string(data), "  \"foundation\"") {
		t.Fatalf("unexpected formatting:\n%s", data)
	}

	loaded, err := LoadOutputs(path)
	if err != nil {
		t.Fatalf("LoadOutputs: %v", err)
	}
	if got := loaded.GetString("foundation.identityPrincipalId"); got != "principal" {
		t.Errorf("GetString = %q", got)
	}
	if got := loaded.GetString("eventgrid.eventGridDomainEndpoint"); got != "https://evg.example/api/events" {
		t.Errorf("eventgrid output = %q", got)
	}
	if got := loaded.Get("shared.loginServer"); got != "acr.azurecr.io" {
		t.Errorf("Get = %v", got)
	}
	if got := loaded.Get("foundation.missing"); got != nil {
		t.Errorf("missing path = %v, want nil", got)
	}
	if got := loaded.Get("nope.deep"); got != nil {
		t.Errorf("missing unit = %v, want nil", got)
	}
}

func TestLoadOutputsMissing(t *testing.T) {
	outputs, err := LoadOutputs(filepath.Join(t.TempDir(), "absent.json"))
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if len(outputs.unitDocument()) != 0 {
		t.Fatalf("expected empty outputs")
	}
}

func TestLoadOutputsMalformed(t *testing.T) {
	path := filepath.Join(t.TempDir(), "bad.json")
	if err := os.WriteFile(path, []byte("{not json"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadOutputs(path); err == nil {
		t.Fatal("expected an error for malformed JSON")
	}
}

func TestWriteFileAtomic(t *testing.T) {
	path := filepath.Join(t.TempDir(), "nested", "secret.env")
	if err := WriteFileAtomic(path, []byte("TOKEN=1\n"), 0o600); err != nil {
		t.Fatalf("WriteFileAtomic: %v", err)
	}
	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	if info.Mode().Perm() != 0o600 {
		t.Errorf("mode = %o, want 600", info.Mode().Perm())
	}
	data, _ := os.ReadFile(path)
	if string(data) != "TOKEN=1\n" {
		t.Errorf("content = %q", data)
	}
	entries, _ := os.ReadDir(filepath.Dir(path))
	for _, entry := range entries {
		if strings.Contains(entry.Name(), ".tmp-") {
			t.Errorf("temp file left behind: %s", entry.Name())
		}
	}
}

func TestOutputsUnknownFieldsPreserved(t *testing.T) {
	raw := `{"foundation":{"identityId":"x","futureField":"y"}}`
	path := filepath.Join(t.TempDir(), "o.json")
	if err := os.WriteFile(path, []byte(raw), 0o644); err != nil {
		t.Fatal(err)
	}
	outputs, err := LoadOutputs(path)
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("foundation.futureField") != "y" {
		t.Fatalf("future field lost: %+v", outputs.Foundation)
	}
	data, _ := json.Marshal(outputs)
	if !strings.Contains(string(data), "futureField") {
		t.Fatalf("future field not re-serialized: %s", data)
	}
}
