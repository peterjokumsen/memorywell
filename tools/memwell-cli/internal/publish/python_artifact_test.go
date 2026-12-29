package publish

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestPreparePythonArtifactIsCleanDeterministicAndIncludesCoreWheel(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	root := opts.Config.Root
	seedPythonPublishFixture(t, root)
	artifact, err := preparePythonArtifact(opts, "bff")
	if err != nil {
		t.Fatalf("prepare artifact: %v", err)
	}
	if artifact.WheelSHA == "" || artifact.ManifestPath == "" {
		t.Fatalf("artifact = %+v", artifact)
	}
	if _, err := os.Stat(artifact.ZipPath); err != nil {
		t.Fatalf("zip artifact: %v", err)
	}
	manifestBytes, err := os.ReadFile(artifact.ManifestPath)
	if err != nil {
		t.Fatal(err)
	}
	var manifest map[string]any
	if err := json.Unmarshal(manifestBytes, &manifest); err != nil {
		t.Fatal(err)
	}
	if manifest["runtime"].(map[string]any)["name"] != "python" ||
		manifest["runtime"].(map[string]any)["version"] != "3.11" {
		t.Fatalf("manifest runtime = %+v", manifest["runtime"])
	}
	if manifest["packageName"] != "memorywell-bff" {
		t.Fatalf("manifest packageName = %v", manifest["packageName"])
	}
	files := manifest["files"].(map[string]any)
	for _, required := range []string{"function_app.py", "host.json", "requirements.txt", "memorywell_bff/__init__.py"} {
		if _, ok := files[required]; !ok {
			t.Fatalf("manifest missing %s: %+v", required, files)
		}
	}
	if _, ok := files["local.settings.json"]; ok {
		t.Fatal("manifest must not include local.settings.json")
	}
	for name := range files {
		lower := strings.ToLower(name)
		for _, forbidden := range []string{".cs", ".csproj", ".dll", "tests/", "__pycache__", ".venv", ".env"} {
			if strings.Contains(lower, forbidden) || strings.HasSuffix(lower, forbidden) {
				t.Fatalf("artifact contains forbidden path %s", name)
			}
		}
	}
	req, err := os.ReadFile(filepath.Join(artifact.StagingDir, "requirements.txt"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(req), "azure-functions==1.26.0") ||
		!strings.Contains(string(req), "./wheels/memorywell_core-0.1.0-py3-none-any.whl") {
		t.Fatalf("requirements = %s", req)
	}
	wheelReader, err := zip.OpenReader(artifact.WheelPath)
	if err != nil {
		t.Fatal(err)
	}
	defer wheelReader.Close()
	found := map[string]bool{}
	for _, entry := range wheelReader.File {
		found[entry.Name] = true
	}
	for _, expected := range []string{
		"memorywell_core/__init__.py",
		"memorywell_core-0.1.0.dist-info/METADATA",
		"memorywell_core-0.1.0.dist-info/WHEEL",
		"memorywell_core-0.1.0.dist-info/RECORD",
	} {
		if !found[expected] {
			t.Fatalf("core wheel missing %s: %+v", expected, found)
		}
	}
	zipReader, err := zip.OpenReader(artifact.ZipPath)
	if err != nil {
		t.Fatal(err)
	}
	defer zipReader.Close()
	zipNames := map[string]bool{}
	for _, entry := range zipReader.File {
		zipNames[entry.Name] = true
	}
	if !zipNames["package_manifest.json"] || !zipNames["function_app.py"] || zipNames["local.settings.json"] {
		t.Fatalf("zip entries = %+v", zipNames)
	}
	firstWheel := fileDigestForTest(t, artifact.WheelPath)
	firstZip := fileDigestForTest(t, artifact.ZipPath)

	secondOpts, _ := newPublishOptions(t, nil)
	seedPythonPublishFixture(t, secondOpts.Config.Root)
	second, err := preparePythonArtifact(secondOpts, "bff")
	if err != nil {
		t.Fatal(err)
	}
	if fileDigestForTest(t, second.WheelPath) != firstWheel {
		t.Fatal("core wheel build is not deterministic")
	}
	if fileDigestForTest(t, second.ZipPath) != firstZip {
		t.Fatal("python artifact zip is not deterministic")
	}
	secondManifest, _ := os.ReadFile(second.ManifestPath)
	if !bytes.Equal(manifestBytes, secondManifest) {
		t.Fatalf("manifest differs:\n%s\n%s", manifestBytes, secondManifest)
	}
}

func TestPythonArtifactRejectsUnsafeOrInvalidInputs(t *testing.T) {
	cases := []struct {
		name   string
		mutate func(t *testing.T, root string)
	}{
		{
			name: "symlink in package",
			mutate: func(t *testing.T, root string) {
				target := filepath.Join(root, "backends", "bff", "memorywell_bff", "evil.py")
				if err := os.Symlink(filepath.Join(root, "backends", "core", "memorywell_core", "__init__.py"), target); err != nil {
					t.Skipf("symlink unavailable: %v", err)
				}
			},
		},
		{
			name: "unpinned requirement",
			mutate: func(t *testing.T, root string) {
				writeFile(t, filepath.Join(root, "backends", "bff", "requirements.txt"), "azure-functions>=1\n")
			},
		},
		{
			name: "editable workspace requirement",
			mutate: func(t *testing.T, root string) {
				writeFile(t, filepath.Join(root, "backends", "bff", "requirements.txt"), "-e ../core\nazure-functions==1.26.0\n")
			},
		},
		{
			name: "wrong python runtime",
			mutate: func(t *testing.T, root string) {
				writeFile(t, filepath.Join(root, ".github", "toolchains", "python-version"), "3.12\n")
			},
		},
		{
			name: "missing function entry point",
			mutate: func(t *testing.T, root string) {
				_ = os.Remove(filepath.Join(root, "backends", "bff", "function_app.py"))
			},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			opts, _ := newPublishOptions(t, nil)
			seedPythonPublishFixture(t, opts.Config.Root)
			tc.mutate(t, opts.Config.Root)
			if _, err := preparePythonArtifact(opts, "bff"); err == nil {
				t.Fatalf("expected artifact validation failure for %s", tc.name)
			}
		})
	}
}

func TestPythonArtifactExcludesLegacySecretsAndTests(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	root := opts.Config.Root
	seedPythonPublishFixture(t, root)
	writeFile(t, filepath.Join(root, "backends", "bff", "memorywell_bff", "Leftover.cs"), "class X {}")
	writeFile(t, filepath.Join(root, "backends", "bff", "memorywell_bff", ".env"), "SECRET=x\n")
	writeFile(t, filepath.Join(root, "backends", "bff", "memorywell_bff", "tests", "test_x.py"), "def test_x():\n    pass\n")
	writeFile(t, filepath.Join(root, "backends", "bff", "memorywell_bff", "__pycache__", "x.py"), "X=1\n")
	artifact, err := preparePythonArtifact(opts, "bff")
	if err != nil {
		t.Fatal(err)
	}
	for _, forbidden := range []string{
		filepath.Join(artifact.StagingDir, "memorywell_bff", "Leftover.cs"),
		filepath.Join(artifact.StagingDir, "memorywell_bff", ".env"),
		filepath.Join(artifact.StagingDir, "memorywell_bff", "tests"),
		filepath.Join(artifact.StagingDir, "memorywell_bff", "__pycache__"),
	} {
		assertNoPath(t, forbidden)
	}
	manifestBytes, _ := os.ReadFile(artifact.ManifestPath)
	for _, forbidden := range []string{"Leftover.cs", ".env", "test_x.py", "__pycache__"} {
		if strings.Contains(string(manifestBytes), forbidden) {
			t.Fatalf("manifest contains forbidden %s", forbidden)
		}
	}
	zipReader, err := zip.OpenReader(artifact.ZipPath)
	if err != nil {
		t.Fatal(err)
	}
	defer zipReader.Close()
	for _, entry := range zipReader.File {
		for _, forbidden := range []string{"Leftover.cs", ".env", "test_x.py", "__pycache__"} {
			if strings.Contains(entry.Name, forbidden) {
				t.Fatalf("zip contains forbidden %s", entry.Name)
			}
		}
	}
}
