package config

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// Outputs is the typed schema of .provision-outputs.json. Units are kept as
// maps so unknown values written by Bicep are preserved on round-trip.
type Outputs struct {
	Foundation   map[string]any `json:"foundation,omitempty"`
	Databases    map[string]any `json:"databases,omitempty"`
	Functions    map[string]any `json:"functions,omitempty"`
	BFF          map[string]any `json:"bff,omitempty"`
	ContainerApp map[string]any `json:"containerapp,omitempty"`
	EventGrid    map[string]any `json:"eventgrid,omitempty"`
	Shared       map[string]any `json:"shared,omitempty"`
	Storage      map[string]any `json:"storage,omitempty"`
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
	case "containerapp":
		return o.ContainerApp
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
	case "containerapp":
		o.ContainerApp = values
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
		{"containerapp", o.ContainerApp},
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
