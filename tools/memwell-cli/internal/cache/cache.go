// Package cache owns the provision/publish skip caches and content
// fingerprints shared by the CLI commands.
package cache

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

// Entry is one cached unit.
type Entry struct {
	Success     bool   `json:"success"`
	Fingerprint string `json:"fingerprint"`
	Timestamp   string `json:"timestamp,omitempty"`
}

// Load reads a cache file. A missing or corrupt file yields an empty cache,
// matching the Python scripts.
func Load(path string) map[string]Entry {
	entries := map[string]Entry{}
	data, err := os.ReadFile(path)
	if err != nil {
		return entries
	}
	if err := json.Unmarshal(data, &entries); err != nil || entries == nil {
		return map[string]Entry{}
	}
	return entries
}

// Save writes the cache atomically.
func Save(path string, entries map[string]Entry) error {
	data, err := json.MarshalIndent(entries, "", "  ")
	if err != nil {
		return fmt.Errorf("marshal cache: %w", err)
	}
	return config.WriteFileAtomic(path, append(data, '\n'), 0o644)
}

// Skip reports whether unit can be skipped: a successful entry with the same
// fingerprint, unless caching is ignored.
func Skip(entries map[string]Entry, unit, fingerprint string, ignore bool) bool {
	if ignore {
		return false
	}
	entry, ok := entries[unit]
	return ok && entry.Success && entry.Fingerprint == fingerprint
}

// Record stores a successful unit.
func Record(entries map[string]Entry, unit, fingerprint, timestamp string) {
	entries[unit] = Entry{Success: true, Fingerprint: fingerprint, Timestamp: timestamp}
}

// Ignored reports whether an explicit flag or one of the documented env
// variables disables provisioning cache reads.
func Ignored(flag bool) bool {
	if flag {
		return true
	}
	for _, name := range []string{"IGNORE_PROVISION_CACHE", "NO_PROVISION_CACHE", "SKIP_PROVISION_CACHE"} {
		switch strings.ToLower(strings.TrimSpace(os.Getenv(name))) {
		case "1", "true", "yes", "on":
			return true
		}
	}
	return false
}

// FileFingerprint hashes file contents in order; missing files hash a stable
// sentinel so additions/removals change the digest.
func FileFingerprint(paths ...string) string {
	hash := sha256.New()
	for _, path := range paths {
		data, err := os.ReadFile(path)
		if err != nil {
			hash.Write([]byte("<missing>"))
			continue
		}
		hash.Write(data)
	}
	return hex.EncodeToString(hash.Sum(nil))
}

// HashText returns a stable SHA-256 digest of arbitrary fingerprint text.
func HashText(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}

// InfraFingerprint hashes every file under infra/ plus any route/config inputs.
// Provision steps use it instead of a single template hash so transitive module
// changes, storage queue definitions and route inputs cannot be skipped by a
// stale cache hit.
func InfraFingerprint(root string, inputs ...string) string {
	hash := sha256.New()
	base := filepath.Join(root, "infra")
	var files []string
	_ = filepath.WalkDir(base, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() {
			return nil
		}
		rel, relErr := filepath.Rel(root, path)
		if relErr != nil {
			return nil
		}
		files = append(files, filepath.ToSlash(rel))
		return nil
	})
	sort.Strings(files)
	for _, rel := range files {
		hash.Write([]byte(rel))
		hash.Write([]byte{0})
		hashFile(hash, filepath.Join(root, filepath.FromSlash(rel)))
		hash.Write([]byte{0})
	}
	for _, input := range inputs {
		hash.Write([]byte("\x00input\x00"))
		hash.Write([]byte(input))
	}
	return hex.EncodeToString(hash.Sum(nil))
}

var publishSkipDirs = map[string]bool{
	".git": true, "bin": true, "obj": true, "node_modules": true,
	"__pycache__": true, "dist": true, "out": true,
}

var publishSourceSuffixes = map[string]bool{
	".cs": true, ".csproj": true, ".json": true, ".config": true, ".xml": true,
	".props": true, ".targets": true, ".razor": true, ".html": true, ".ts": true, ".js": true,
	".py": true, ".toml": true, ".txt": true,
}

// DirFingerprint hashes source/config files under root, skipping build
// artifacts the same way publish.py does.
func DirFingerprint(root string) string {
	hash := sha256.New()
	info, err := os.Stat(root)
	if err != nil {
		return hex.EncodeToString(hash.Sum(nil))
	}
	if !info.IsDir() {
		hashFile(hash, root)
		return hex.EncodeToString(hash.Sum(nil))
	}
	files := fingerprintFiles(root)
	sort.Strings(files)
	for _, rel := range files {
		hash.Write([]byte(rel))
		hashFile(hash, filepath.Join(root, rel))
	}
	return hex.EncodeToString(hash.Sum(nil))
}

// fingerprintFiles walks root and returns relative paths of files that belong
// in the fingerprint.
func fingerprintFiles(root string) []string {
	var files []string
	_ = filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		rel, relErr := filepath.Rel(root, path)
		if relErr != nil {
			return nil
		}
		if isSkippedPath(rel) {
			if entry.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		if entry.IsDir() {
			return nil
		}
		if isFingerprintSource(path, entry.Name()) {
			files = append(files, rel)
		}
		return nil
	})
	return files
}

func isSkippedPath(rel string) bool {
	for _, part := range strings.Split(rel, string(filepath.Separator)) {
		if publishSkipDirs[part] {
			return true
		}
	}
	return false
}

func isFingerprintSource(path, name string) bool {
	return publishSourceSuffixes[strings.ToLower(filepath.Ext(path))] || name == "Dockerfile" || name == ".env"
}

func hashFile(hash io.Writer, path string) {
	data, err := os.ReadFile(path)
	if err != nil {
		hash.Write([]byte("<unreadable>"))
		return
	}
	hash.Write(data)
}
