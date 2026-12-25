package config

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// Provenance identifies the subscription, base, environment and profile that
// produced an outputs or cache file. It prevents an environment from consuming
// another environment's outputs or artifacts.
type Provenance struct {
	SubscriptionID string `json:"subscriptionId,omitempty"`
	BaseName       string `json:"baseName,omitempty"`
	Environment    string `json:"environment,omitempty"`
	Profile        string `json:"profile,omitempty"`
}

// ProvenanceFor resolves provenance for cfg.
func ProvenanceFor(cfg Config) *Provenance {
	return &Provenance{
		SubscriptionID: cfg.SubscriptionID,
		BaseName:       cfg.BaseName,
		Environment:    cfg.Environment,
		Profile:        cfg.Profile().Name,
	}
}

// Matches reports whether this provenance matches cfg.
func (p *Provenance) Matches(cfg Config) bool {
	if p == nil {
		return false
	}
	expected := ProvenanceFor(cfg)
	return p.SubscriptionID == expected.SubscriptionID &&
		p.BaseName == expected.BaseName &&
		p.Environment == expected.Environment &&
		p.Profile == expected.Profile
}

// Outputs is the typed schema of isolated provisioning outputs. Units are kept
// as maps so unknown values written by Bicep are preserved on round-trip.
type Outputs struct {
	Provenance *Provenance    `json:"provenance,omitempty"`
	Foundation map[string]any `json:"foundation,omitempty"`
	Databases  map[string]any `json:"databases,omitempty"`
	Functions  map[string]any `json:"functions,omitempty"`
	BFF        map[string]any `json:"bff,omitempty"`
	EventGrid  map[string]any `json:"eventgrid,omitempty"`
	Shared     map[string]any `json:"shared,omitempty"`
	Storage    map[string]any `json:"storage,omitempty"`
}

// SetProvenance stamps the outputs with the producing configuration.
func (o *Outputs) SetProvenance(cfg Config) {
	o.Provenance = ProvenanceFor(cfg)
}

// ValidateProvenance rejects outputs from another subscription/base/environment
// profile. A missing provenance record is accepted only for the default
// isolated outputs path; explicit override paths and legacy files must carry
// matching provenance.
func (o *Outputs) ValidateProvenance(cfg Config, path string) error {
	if o.Provenance != nil {
		if !o.Provenance.Matches(cfg) {
			return fmt.Errorf(
				"outputs provenance mismatch: file is %s/%s/%s (%s), expected %s/%s/%s (%s)",
				o.Provenance.SubscriptionID, o.Provenance.BaseName, o.Provenance.Environment, o.Provenance.Profile,
				cfg.SubscriptionID, cfg.BaseName, cfg.Environment, cfg.Profile().Name,
			)
		}
		return nil
	}
	if path != "" && cfg.IsDefaultOutputsPath(path) {
		return nil
	}
	if filepath.Clean(path) == filepath.Clean(cfg.LegacyOutputsPath()) {
		return fmt.Errorf("legacy outputs file %s has no provenance; re-run provision to write the isolated outputs file", path)
	}
	return fmt.Errorf("outputs file %s has no provenance; refusing to reuse it across environments or override paths", path)
}

// LoadOutputsFor reads path and enforces provenance against cfg.
func LoadOutputsFor(path string, cfg Config) (*Outputs, error) {
	outputs, err := LoadOutputs(path)
	if err != nil {
		return nil, err
	}
	if err := outputs.ValidateProvenance(cfg, path); err != nil {
		return nil, err
	}
	return outputs, nil
}

// LoadOutputs reads path. A missing file yields empty outputs; malformed JSON
// is an error so drift is never silently discarded.
func LoadOutputs(path string) (*Outputs, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return &Outputs{}, nil
		}
		return nil, fmt.Errorf("read outputs %s: %w", path, err)
	}
	outputs := &Outputs{}
	if err := json.Unmarshal(data, outputs); err != nil {
		return nil, fmt.Errorf("parse outputs %s: %w", path, err)
	}
	return outputs, nil
}

// Save writes the outputs atomically with the same 2-space JSON formatting as
// the Python scripts.
func (o *Outputs) Save(path string) error {
	data, err := json.MarshalIndent(o, "", "  ")
	if err != nil {
		return fmt.Errorf("marshal outputs: %w", err)
	}
	return WriteFileAtomic(path, append(data, '\n'), 0o644)
}

// Unit returns the map for a unit name ("foundation", "databases", ...).
func (o *Outputs) Unit(name string) map[string]any {
	switch name {
	case "foundation":
		return o.Foundation
	case "databases":
		return o.Databases
	case "functions":
		return o.Functions
	case "bff":
		return o.BFF
	case "eventgrid":
		return o.EventGrid
	case "shared":
		return o.Shared
	case "storage":
		return o.Storage
	default:
		return nil
	}
}

// SetUnit replaces one unit's values.
func (o *Outputs) SetUnit(name string, values map[string]any) {
	switch name {
	case "foundation":
		o.Foundation = values
	case "databases":
		o.Databases = values
	case "functions":
		o.Functions = values
	case "bff":
		o.BFF = values
	case "eventgrid":
		o.EventGrid = values
	case "shared":
		o.Shared = values
	case "storage":
		o.Storage = values
	}
}

// Get resolves a dotted path such as "foundation.identityPrincipalId". Missing
// segments return nil, mirroring the Python _jq helper.
func (o *Outputs) Get(path string) any {
	var current any = o.unitDocument()
	for _, part := range strings.Split(strings.Trim(path, "."), ".") {
		doc, ok := current.(map[string]any)
		if !ok {
			return nil
		}
		current, ok = doc[part]
		if !ok {
			return nil
		}
	}
	return current
}

// GetString is Get with a string assertion ("" when absent).
func (o *Outputs) GetString(path string) string {
	value, _ := o.Get(path).(string)
	return value
}

func (o *Outputs) unitDocument() map[string]any {
	doc := map[string]any{}
	units := []struct {
		name   string
		values map[string]any
	}{
		{"foundation", o.Foundation},
		{"databases", o.Databases},
		{"functions", o.Functions},
		{"bff", o.BFF},
		{"eventgrid", o.EventGrid},
		{"shared", o.Shared},
		{"storage", o.Storage},
	}
	for _, unit := range units {
		if unit.values != nil {
			doc[unit.name] = unit.values
		}
	}
	return doc
}

// WriteFileAtomic writes data to path through a temp file in the same
// directory, fsyncs and renames it into place.
func WriteFileAtomic(path string, data []byte, perm os.FileMode) error {
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return fmt.Errorf("create %s: %w", dir, err)
	}
	file, err := os.CreateTemp(dir, "."+filepath.Base(path)+".tmp-*")
	if err != nil {
		return fmt.Errorf("create temp file for %s: %w", path, err)
	}
	tmp := file.Name()
	defer os.Remove(tmp)
	if err := file.Chmod(perm); err != nil {
		file.Close()
		return fmt.Errorf("chmod %s: %w", tmp, err)
	}
	if _, err := file.Write(data); err != nil {
		file.Close()
		return fmt.Errorf("write %s: %w", tmp, err)
	}
	if err := file.Sync(); err != nil {
		file.Close()
		return fmt.Errorf("sync %s: %w", tmp, err)
	}
	if err := file.Close(); err != nil {
		return fmt.Errorf("close %s: %w", tmp, err)
	}
	if err := os.Rename(tmp, path); err != nil {
		return fmt.Errorf("rename %s to %s: %w", tmp, path, err)
	}
	return nil
}
