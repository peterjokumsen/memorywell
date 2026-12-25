package publish

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func withTTYLogger(opts Options, buf *bytes.Buffer) Options {
	tty := true
	opts.Log = log.New(log.Options{
		Root:    opts.Config.Root,
		Format:  log.FormatLocal,
		Out:     buf,
		Data:    &bytes.Buffer{},
		TTY:     &tty,
		Unicode: true,
		Now:     opts.Now,
	})
	return opts
}

func TestPublishFunctionsCacheHitSkipsProgressAndSummary(t *testing.T) {
	opts, buf := newPublishOptions(t, nil)
	opts = withTTYLogger(opts, buf)
	fp := cache.DirFingerprint(filepath.Join(opts.Config.Root, "backends", "workers"))
	entries := map[string]cache.Entry{}
	cache.Record(entries, "publish:functions", scopedFingerprint(opts.Config, fp), "")
	if err := cache.Save(opts.Config.PublishCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if code := PublishFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{"[cache-hit]", "Publishing functions: 0 completed, 1 skipped, 0 failed", "code unchanged"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "check-prerequisites") || strings.Contains(out, "Publishing .NET Functions") {
		t.Fatalf("cache-hit created child progress/actions:\n%s", out)
	}
}

func TestPublishFailureSummary(t *testing.T) {
	opts, buf := newPublishOptions(t, nil)
	opts.LookPath = func(string) bool { return false }
	if code := PublishFunctions(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, want := range []string{
		"Publishing failed (publish functions; exit code: 1; elapsed:",
		"Failed step: check-prerequisites",
		"Next step:", "Full log: ",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func TestPublishAllProgressHierarchy(t *testing.T) {
	handler := func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group show"):
			return az.Result{Stdout: "Succeeded\n"}
		case strings.Contains(joined, "functionapp show") && strings.Contains(joined, "defaultHostName"):
			return az.Result{Stdout: "func-mock.azurewebsites.net\n"}
		case strings.Contains(joined, "functionapp show"):
			return az.Result{Stdout: "Running\n"}
		case strings.Contains(joined, "storage account show"):
			return az.Result{Stdout: "https://mock.blob.core.windows.net/\n"}
		case strings.Contains(joined, "staticwebapp secrets list"):
			return az.Result{Stdout: "token\n"}
		case strings.Contains(joined, "staticwebapp show"):
			return az.Result{Stdout: "westeurope\n"}
		}
		return az.Result{}
	}
	opts, buf := newPublishOptions(t, handler)
	opts = withTTYLogger(opts, buf)
	writeFile(t, filepath.Join(opts.Config.Root, "backends", "workers", "MemoryWell.Workers.csproj"), "<Project />")
	writeFile(t, filepath.Join(opts.Config.Root, "backends", "bff", "local.settings.json"), "{}")
	outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff-mw-dev"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	opts.Log.SetDryRun(true)
	if code := PublishAll(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"Publishing all",
		"Publishing functions",
		"Publishing BFF",
		"Publishing web",
		"Publishing all: 3 completed, 0 skipped, 0 failed",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func snapshotTree(t *testing.T, dir string) string {
	t.Helper()
	if dir == "" {
		return ""
	}
	var entries []string
	err := filepath.Walk(dir, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			if os.IsNotExist(err) {
				return nil
			}
			return err
		}
		rel, _ := filepath.Rel(dir, path)
		entries = append(entries, rel+":"+info.Mode().String()+":"+info.ModTime().String())
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return strings.Join(entries, "\n")
}
