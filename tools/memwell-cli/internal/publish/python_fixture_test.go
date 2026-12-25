package publish

import (
	"os"
	"path/filepath"
	"testing"
)

func seedPythonPublishFixture(t *testing.T, root string) {
	t.Helper()
	writeFile(t, filepath.Join(root, ".github", "toolchains", "python-version"), "3.11\n")
	writeFile(t, filepath.Join(root, "backends", "pyproject.toml"), "[tool.uv.workspace]\nmembers = [\"core\", \"bff\", \"workers\"]\n")
	writeFile(t, filepath.Join(root, "backends", "uv.lock"), "version = 1\n[[package]]\nname = \"memorywell-core\"\nversion = \"0.1.0\"\n")
	writeFile(t, filepath.Join(root, "backends", "core", "pyproject.toml"), "[project]\nname = \"memorywell-core\"\nversion = \"0.1.0\"\n")
	writeFile(t, filepath.Join(root, "backends", "core", "memorywell_core", "__init__.py"), "\"\"\"core\"\"\"\n__version__ = \"0.1.0\"\n")
	for _, host := range []string{"bff", "workers"} {
		writeFile(t, filepath.Join(root, "backends", host, "pyproject.toml"), "[project]\nname = \"memorywell-"+host+"\"\nversion = \"0.1.0\"\n")
		writeFile(t, filepath.Join(root, "backends", host, "function_app.py"), "def app():\n    return None\n")
		writeFile(t, filepath.Join(root, "backends", host, "host.json"), "{\"version\": \"2.0\"}\n")
		writeFile(t, filepath.Join(root, "backends", host, "requirements.txt"), "azure-functions==1.26.0\nazure-cosmos==4.17.2\n")
		writeFile(t, filepath.Join(root, "backends", host, ".funcignore"), "tests/\nlocal.settings.json\n.venv/\n__pycache__/\n")
		module := "memorywell_bff"
		if host == "workers" {
			module = "memorywell_workers"
		}
		writeFile(t, filepath.Join(root, "backends", host, module, "__init__.py"), "\"\"\"package\"\"\"\n")
		writeFile(t, filepath.Join(root, "backends", host, "local.settings.json"), "{\"IsEncrypted\":false,\"Values\":{\"FUNCTIONS_WORKER_RUNTIME\":\"python\",\"sentinel\":\"keep\"}}\n")
	}
}

func seedPythonCoreChange(t *testing.T, root string) {
	t.Helper()
	writeFile(t, filepath.Join(root, "backends", "core", "memorywell_core", "changed.py"), "CHANGED = True\n")
}

func fileDigestForTest(t *testing.T, path string) string {
	t.Helper()
	digest, err := readFileDigest(path)
	if err != nil {
		t.Fatalf("digest %s: %v", path, err)
	}
	return digest
}

func assertNoPath(t *testing.T, path string) {
	t.Helper()
	if _, err := os.Stat(path); err == nil {
		t.Fatalf("expected path to be absent: %s", path)
	}
}
