package cache

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeFile(t *testing.T, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestFileFingerprint(t *testing.T) {
	dir := t.TempDir()
	a := filepath.Join(dir, "a")
	b := filepath.Join(dir, "b")
	writeFile(t, a, "one")
	writeFile(t, b, "two")

	first := FileFingerprint(a, b)
	if first != FileFingerprint(a, b) {
		t.Fatal("fingerprint is not deterministic")
	}
	if first == FileFingerprint(b, a) {
		t.Fatal("fingerprint should depend on order")
	}
	writeFile(t, a, "changed")
	if first == FileFingerprint(a, b) {
		t.Fatal("fingerprint should change with content")
	}
	if FileFingerprint(filepath.Join(dir, "missing")) == FileFingerprint(a) {
		t.Fatal("missing file should hash differently")
	}
}

func TestDirFingerprintIgnoresBuildArtifacts(t *testing.T) {
	root := t.TempDir()
	writeFile(t, filepath.Join(root, "src", "main.py"), "code")
	writeFile(t, filepath.Join(root, "__pycache__", "main.pyc"), "binary")
	writeFile(t, filepath.Join(root, "node_modules", "x.ts"), "dep")
	writeFile(t, filepath.Join(root, "README.md"), "docs")

	first := DirFingerprint(root)
	writeFile(t, filepath.Join(root, "__pycache__", "main.pyc"), "changed")
	writeFile(t, filepath.Join(root, "node_modules", "x.ts"), "changed")
	writeFile(t, filepath.Join(root, "README.md"), "changed")
	if DirFingerprint(root) != first {
		t.Fatal("ignored paths should not affect the fingerprint")
	}

	writeFile(t, filepath.Join(root, "src", "main.py"), "changed")
	if DirFingerprint(root) == first {
		t.Fatal("source change should affect the fingerprint")
	}
}

func TestDirFingerprintSingleFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "file.txt")
	writeFile(t, path, "content")
	if DirFingerprint(path) == DirFingerprint(filepath.Join(t.TempDir(), "other.txt")) {
		t.Fatal("different files should hash differently")
	}
}

func TestSaveLoadRoundTrip(t *testing.T) {
	path := filepath.Join(t.TempDir(), "cache.json")
	entries := map[string]Entry{}
	Record(entries, "unit", "fp", "2026-01-01T00:00:00Z")
	if err := Save(path, entries); err != nil {
		t.Fatalf("Save: %v", err)
	}
	loaded := Load(path)
	if !Skip(loaded, "unit", "fp", false) {
		t.Fatalf("cache should hit: %+v", loaded)
	}
	if Skip(loaded, "unit", "other", false) {
		t.Fatal("fingerprint mismatch should not hit")
	}
	if Skip(loaded, "unit", "fp", true) {
		t.Fatal("ignore should bypass the cache")
	}
}

func TestLoadCorruptOrMissing(t *testing.T) {
	if entries := Load(filepath.Join(t.TempDir(), "absent.json")); len(entries) != 0 {
		t.Fatalf("missing cache = %+v", entries)
	}
	path := filepath.Join(t.TempDir(), "bad.json")
	writeFile(t, path, "{not json")
	if entries := Load(path); len(entries) != 0 {
		t.Fatalf("corrupt cache = %+v", entries)
	}
}

func TestIgnored(t *testing.T) {
	if !Ignored(true) {
		t.Fatal("explicit flag should ignore")
	}
	for _, name := range []string{"IGNORE_PROVISION_CACHE", "NO_PROVISION_CACHE", "SKIP_PROVISION_CACHE"} {
		t.Run(name, func(t *testing.T) {
			t.Setenv(name, "yes")
			if !Ignored(false) {
				t.Fatalf("%s should ignore", name)
			}
		})
	}
	t.Setenv("IGNORE_PROVISION_CACHE", "0")
	if Ignored(false) {
		t.Fatal("0 should not ignore")
	}
}

func TestLoadNullCache(t *testing.T) {
	path := filepath.Join(t.TempDir(), "null.json")
	writeFile(t, path, "null")
	entries := Load(path)
	if entries == nil {
		t.Fatal("Load returned a nil map for a null cache")
	}
	Record(entries, "unit", "fp", "")
	if !Skip(entries, "unit", "fp", false) {
		t.Fatal("record after null cache failed")
	}
}

func TestInfraFingerprintIncludesTransitiveModulesAndRouteInputs(t *testing.T) {
	root := t.TempDir()
	writeFile(t, filepath.Join(root, "infra", "foundation.bicep"), "foundation")
	writeFile(t, filepath.Join(root, "infra", "modules", "storage.bicep"), "queues v1")
	first := InfraFingerprint(root)
	if first != InfraFingerprint(root) {
		t.Fatal("infra fingerprint not deterministic")
	}
	writeFile(t, filepath.Join(root, "infra", "modules", "storage.bicep"), "queues v2")
	if second := InfraFingerprint(root); second == first {
		t.Fatal("transitive module change must invalidate fingerprint")
	}
	if routeChanged := InfraFingerprint(root, "queue-routes-v1"); routeChanged == InfraFingerprint(root) {
		t.Fatal("route input must affect fingerprint")
	}
	if !strings.EqualFold(InfraFingerprint(root, "queue-routes-v1"), InfraFingerprint(root, "queue-routes-v1")) {
		t.Fatal("route input fingerprint not deterministic")
	}
}
