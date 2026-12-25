package clearcache

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

func setup(t *testing.T) (Options, *bytes.Buffer, *bytes.Buffer, string, string) {
	t.Helper()
	root := t.TempDir()
	provision := filepath.Join(t.TempDir(), "provision-cache.json")
	cfg := config.FromEnv(root, map[string]string{"BASE_NAME": "mw"})
	publish := cfg.PublishCachePath()
	t.Setenv("PROVISION_CACHE_FILE", provision)
	cfg.CacheDir = t.TempDir()
	stdout, stderr := &bytes.Buffer{}, &bytes.Buffer{}
	return Options{Config: cfg, Out: stdout, Err: stderr}, stdout, stderr, provision, publish
}

func touch(t *testing.T, path string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte("{}"), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestRunAll(t *testing.T) {
	opts, stdout, _, provision, publish := setup(t)
	touch(t, provision)
	touch(t, publish)
	if code := Run(opts, "all"); code != 0 {
		t.Fatalf("code = %d", code)
	}
	for _, path := range []string{provision, publish} {
		if _, err := os.Stat(path); !os.IsNotExist(err) {
			t.Fatalf("%s still exists", path)
		}
		if !strings.Contains(stdout.String(), "Removed "+path) {
			t.Fatalf("stdout = %q", stdout.String())
		}
	}
}

func TestRunSingleTarget(t *testing.T) {
	opts, _, _, provision, publish := setup(t)
	touch(t, provision)
	touch(t, publish)
	if code := Run(opts, "publish"); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if _, err := os.Stat(provision); err != nil {
		t.Fatal("provision cache should remain")
	}
	if _, err := os.Stat(publish); !os.IsNotExist(err) {
		t.Fatal("publish cache should be removed")
	}
}

func TestRunMissingFiles(t *testing.T) {
	opts, stdout, _, _, _ := setup(t)
	if code := Run(opts, "provision"); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stdout.String(), "Not found:") {
		t.Fatalf("stdout = %q", stdout.String())
	}
}

func TestRunUnknownTarget(t *testing.T) {
	opts, _, stderr, _, _ := setup(t)
	if code := Run(opts, "bogus"); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "Unknown target: bogus") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}
