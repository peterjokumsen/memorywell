package publish

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type fakeHTTP struct{ code int }

func (f fakeHTTP) Do(*http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: f.code, Body: io.NopCloser(strings.NewReader(""))}, nil
}

func newPublishOptions(t *testing.T, h func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	root := t.TempDir()
	seedWebShellDist(t, root)
	cfg := config.FromEnv(root, map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub",
	})
	return Options{
		Config:   cfg,
		Log:      logger,
		Az:       &az.Fake{Handler: h},
		LookPath: func(string) bool { return true },
		Sleep:    func(time.Duration) {},
		HTTP:     fakeHTTP{code: 200},
	}, buf
}

func writeFile(t *testing.T, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

func seedWebShellDist(t *testing.T, root string) string {
	t.Helper()
	shellDist := filepath.Join(root, "dist", "apps", "web-shell", "browser")
	writeFile(t, filepath.Join(shellDist, "index.html"), "<!doctype html><html><head><title>MemoryWell</title></head><body></body></html>")
	writeFile(t, filepath.Join(shellDist, "robots.txt"), "User-agent: *\nAllow: /$\nDisallow: /\n")
	writeFile(t, filepath.Join(shellDist, "staticwebapp.config.json"), `{"globalHeaders":{"Cache-Control":"no-cache, must-revalidate"}}`)
	return shellDist
}

func TestBrunoSetVar(t *testing.T) {
	path := filepath.Join(t.TempDir(), "dev.yml")
	writeFile(t, path, "vars:\n  - name: fns_url\n    value: http://old\n  - name: other\n    value: keep\n")
	if !brunoSetVar(path, "fns_url", "https://new") {
		t.Fatal("variable not updated")
	}
	data, _ := os.ReadFile(path)
	if !strings.Contains(string(data), "value: https://new") || !strings.Contains(string(data), "value: keep") {
		t.Fatalf("content = %s", data)
	}
	if brunoSetVar(path, "missing", "x") {
		t.Fatal("missing variable should return false")
	}
}

func TestBrunoSetVarExactName(t *testing.T) {
	path := filepath.Join(t.TempDir(), "dev.yml")
	writeFile(t, path, "vars:\n  - name: fns_url_x\n    value: keep\n  - name: fns_url\n    value: old\n")
	if !brunoSetVar(path, "fns_url", "new") {
		t.Fatal("variable not updated")
	}
	data, _ := os.ReadFile(path)
	if !strings.Contains(string(data), "name: fns_url_x\n    value: keep") {
		t.Fatalf("prefix entry was modified: %s", data)
	}
	if !strings.Contains(string(data), "name: fns_url\n    value: new") {
		t.Fatalf("exact entry was not updated: %s", data)
	}
}

func TestPublishFunctions(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case cmd.Name == "az" && strings.Contains(joined, "group show"):
			return az.Result{Stdout: "Succeeded\n"}
		case cmd.Name == "az" && strings.Contains(joined, "functionapp show") && strings.Contains(joined, "properties.state"):
			return az.Result{Stdout: "Running\n"}
		case cmd.Name == "az" && strings.Contains(joined, "functionapp show") && strings.Contains(joined, "defaultHostName"):
			return az.Result{Stdout: "func-mw-dev.azurewebsites.net\n"}
		}
		return az.Result{}
	})
	root := opts.Config.Root
	seedPythonPublishFixture(t, root)
	writeFile(t, filepath.Join(root, "bruno", "environments", "dev.yml"), "vars:\n  - name: fns_url\n    value: old\n")

	if code := PublishFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	staging := filepath.Join(root, ".memwell", "publish", "workers")
	var published bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if cmd.Name == "func" && cmd.Args[0] == "azure" {
			published = true
			if cmd.Dir != staging {
				t.Fatalf("func dir = %s, want %s", cmd.Dir, staging)
			}
			joined := strings.Join(cmd.Args, " ")
			if !strings.Contains(joined, "publish func-mw-dev") || !strings.Contains(joined, "--build remote") {
				t.Fatalf("func args = %v", cmd.Args)
			}
			legacyFlag := "--" + "dot" + "net-version"
			if strings.Contains(joined, legacyFlag) {
				t.Fatalf("legacy publish flag still used: %v", cmd.Args)
			}
		}
	}
	if !published {
		t.Fatal("func publish not run")
	}
	if entries := cache.Load(opts.Config.PublishCachePath()); !entries["publish:functions"].Success {
		t.Fatalf("cache = %+v", entries)
	}
	bruno, _ := os.ReadFile(filepath.Join(root, "bruno", "environments", "dev.yml"))
	if !strings.Contains(string(bruno), "https://func-mw-dev.azurewebsites.net") {
		t.Fatalf("bruno = %s", bruno)
	}
}

func TestPublishFunctionsCacheHit(t *testing.T) {
	opts, buf := newPublishOptions(t, nil)
	root := opts.Config.Root
	seedPythonPublishFixture(t, root)
	fingerprint := pythonArtifactFingerprint(root, "workers")
	entries := map[string]cache.Entry{}
	cache.Record(entries, "publish:functions", scopedFingerprint(opts.Config, fingerprint), "")
	if err := cache.Save(opts.Config.PublishCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if code := PublishFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "cache-hit") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestPublishFunctionsMissingFunc(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	opts.LookPath = func(string) bool { return false }
	seedPythonPublishFixture(t, opts.Config.Root)
	if code := PublishFunctions(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
}

func TestPublishFunctionsPrerequisiteFailures(t *testing.T) {
	tests := []struct {
		name    string
		handler func(az.Command) az.Result
	}{
		{"group missing", func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
				return az.Result{ExitCode: 1}
			}
			return az.Result{}
		}},
		{"function app missing", func(cmd az.Command) az.Result {
			joined := strings.Join(cmd.Args, " ")
			if strings.Contains(joined, "group show") {
				return az.Result{Stdout: "Succeeded\n"}
			}
			if strings.Contains(joined, "functionapp show") {
				return az.Result{ExitCode: 1}
			}
			return az.Result{}
		}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, _ := newPublishOptions(t, tt.handler)
			root := opts.Config.Root
			seedPythonPublishFixture(t, root)
			if code := PublishFunctions(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d", code)
			}
		})
	}
}

func TestPublishFunctionsMissingFunctionApp(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "group show") {
			return az.Result{Stdout: "Succeeded\n"}
		}
		if strings.Contains(joined, "properties.state") {
			return az.Result{Stdout: "Running\n"}
		}
		return az.Result{}
	})
	seedPythonPublishFixture(t, opts.Config.Root)
	_ = os.Remove(filepath.Join(opts.Config.Root, "backends", "workers", "function_app.py"))
	if code := PublishFunctions(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
}

func TestPublishFunctionsDryRunDoesNotWrite(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group show"):
			return az.Result{Stdout: "Succeeded\n"}
		case strings.Contains(joined, "properties.state"):
			return az.Result{Stdout: "Running\n"}
		case strings.Contains(joined, "defaultHostName"):
			return az.Result{Stdout: "func-mock.azurewebsites.net\n"}
		}
		return az.Result{}
	})
	root := opts.Config.Root
	seedPythonPublishFixture(t, root)
	settings := `{"IsEncrypted":false,"Values":{"FUNCTIONS_WORKER_RUNTIME":"python","sentinel":"keep"}}`
	writeFile(t, filepath.Join(root, "backends", "workers", "local.settings.json"), settings)
	bruno := "vars:\n  - name: fns_url\n    value: original\n"
	writeFile(t, filepath.Join(root, "bruno", "environments", "dev.yml"), bruno)

	opts.Log.SetDryRun(true)
	if code := PublishFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if data, _ := os.ReadFile(filepath.Join(root, "backends", "workers", "local.settings.json")); string(data) != settings {
		t.Fatalf("local.settings.json was modified in dry-run: %s", data)
	}
	if data, _ := os.ReadFile(filepath.Join(root, "bruno", "environments", "dev.yml")); string(data) != bruno {
		t.Fatalf("bruno dev.yml was modified in dry-run: %s", data)
	}
}

func TestPublishBFF(t *testing.T) {
	t.Run("publishes", func(t *testing.T) {
		opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
		outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff-mw-dev"}}
		if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		seedPythonPublishFixture(t, opts.Config.Root)
		if code := PublishBFF(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
		ran := opts.Az.(*az.Fake).Ran()
		if len(ran) == 0 || ran[len(ran)-1].Name != "func" {
			t.Fatalf("ran = %+v", ran)
		}
		last := ran[len(ran)-1]
		if last.Dir != filepath.Join(opts.Config.Root, ".memwell", "publish", "bff") {
			t.Fatalf("func dir = %s", last.Dir)
		}
		legacyFlag := "--" + "dot" + "net-version"
		if strings.Contains(strings.Join(last.Args, " "), legacyFlag) ||
			!strings.Contains(strings.Join(last.Args, " "), "--build remote") {
			t.Fatalf("func args = %v", last.Args)
		}
	})

	t.Run("env fallback", func(t *testing.T) {
		opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
		t.Setenv("BFF_FUNCTION_APP_NAME", "bff-env")
		seedPythonPublishFixture(t, opts.Config.Root)
		if code := PublishBFF(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
	})

	t.Run("missing app name", func(t *testing.T) {
		opts, buf := newPublishOptions(t, nil)
		seedPythonPublishFixture(t, opts.Config.Root)
		if code := PublishBFF(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
		if !strings.Contains(buf.String(), "BFF function app name") {
			t.Fatalf("output = %q", buf.String())
		}
	})

	t.Run("outputs outside root", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		opts.OutputsPath = "/etc/passwd"
		seedPythonPublishFixture(t, opts.Config.Root)
		if code := PublishBFF(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
	})

	t.Run("missing func", func(t *testing.T) {
		opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
		opts.LookPath = func(string) bool { return false }
		outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff"}}
		if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		seedPythonPublishFixture(t, opts.Config.Root)
		if code := PublishBFF(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
	})
}

func TestPublishWebShellOnly(t *testing.T) {
	t.Setenv("PUBLISH_APPS", "web-shell")
	opts, buf := newPublishOptions(t, func(cmd az.Command) az.Result {
		if len(cmd.Args) > 1 && cmd.Args[0] == "staticwebapp" && cmd.Args[1] == "secrets" {
			return az.Result{Stdout: "token-123\n"}
		}
		return az.Result{}
	})
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	var deployed bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if cmd.Name == "npx" && cmd.Args[0] == "-y" {
			deployed = true
			if cmd.Args[5] != "token-123" {
				t.Fatalf("token arg = %v", cmd.Args)
			}
		}
	}
	if !deployed {
		t.Fatal("swa deploy not run")
	}
	if !strings.Contains(buf.String(), "Published web micro-frontends") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestPublishWebRemote(t *testing.T) {
	t.Setenv("PUBLISH_APPS", "web-dashboard")
	t.Setenv("REMOTES_BASE_URL", "https://example.com/remotes")
	t.Setenv("MFE_STORAGE_ACCOUNT", "stmock")
	opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
	opts.Config.Environment = "test"
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var built bool
	var uploads []string
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := strings.Join(cmd.Args, " ")
		if cmd.Name == "pnpm" && strings.Contains(joined, "web-dashboard") {
			built = true
			if !contains(cmd.Env, "CI=true") {
				t.Fatalf("missing CI env: %v", cmd.Env)
			}
		}
		if cmd.Name == "az" && strings.Contains(joined, "upload-batch") {
			if !strings.Contains(joined, "remotes/web-dashboard") {
				t.Fatalf("args = %s", joined)
			}
			uploads = append(uploads, joined)
		}
	}
	if !built || len(uploads) != 3 {
		t.Fatalf("built=%t uploads=%d %v", built, len(uploads), uploads)
	}
	if !strings.Contains(uploads[0], remoteFreshCacheControl) || strings.Contains(uploads[0], "--pattern") {
		t.Fatalf("fresh upload args = %s", uploads[0])
	}
	if !strings.Contains(uploads[1], remoteImmutableCache) || !strings.Contains(uploads[1], "--pattern "+remoteHashedJSPattern) {
		t.Fatalf("hashed js upload args = %s", uploads[1])
	}
	if !strings.Contains(uploads[2], remoteImmutableCache) || !strings.Contains(uploads[2], "--pattern "+remoteHashedCSSPattern) {
		t.Fatalf("hashed css upload args = %s", uploads[2])
	}
}

func TestRemoteUploadArgsKeepFreshManifestAndImmutableHashedAssetsSeparate(t *testing.T) {
	fresh := strings.Join(remoteUploadArgs("st", "web-dashboard", "/dist", remoteFreshCacheControl, ""), " ")
	if !strings.Contains(fresh, remoteFreshCacheControl) || strings.Contains(fresh, "--pattern") {
		t.Fatalf("fresh args = %s", fresh)
	}
	js := strings.Join(remoteUploadArgs("st", "web-dashboard", "/dist", remoteImmutableCache, remoteHashedJSPattern), " ")
	if !strings.Contains(js, remoteImmutableCache) || !strings.Contains(js, "--pattern "+remoteHashedJSPattern) {
		t.Fatalf("js args = %s", js)
	}
	css := strings.Join(remoteUploadArgs("st", "web-dashboard", "/dist", remoteImmutableCache, remoteHashedCSSPattern), " ")
	if !strings.Contains(css, "--pattern "+remoteHashedCSSPattern) {
		t.Fatalf("css args = %s", css)
	}
}

func TestWaitForHealth(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	opts.HTTP = fakeHTTP{code: 500}
	if waitForHealth(context.Background(), opts, "https://app.example.com/health", 1) {
		t.Fatal("unhealthy endpoint reported healthy")
	}
	opts.HTTP = fakeHTTP{code: 200}
	if !waitForHealth(context.Background(), opts, "https://app.example.com/health", 3) {
		t.Fatal("healthy endpoint not detected")
	}
	if waitForHealth(context.Background(), opts, "http://insecure/health", 1) {
		t.Fatal("insecure URL should be refused")
	}
}

func TestRunDispatch(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	if code := Run(context.Background(), opts, "bogus"); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if code := Run(context.Background(), opts, "containers"); code != 2 {
		t.Fatalf("containers target should be retired, got code = %d", code)
	}
}

func TestPublishAllFlow(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "staticwebapp secrets") {
			return az.Result{Stdout: "token-123\n"}
		}
		return az.Result{}
	})
	root := opts.Config.Root
	seedPythonPublishFixture(t, root)
	outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff-mw-dev"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	entries := map[string]cache.Entry{}
	cache.Record(entries, "publish:functions", scopedFingerprint(opts.Config, pythonArtifactFingerprint(root, "workers")), "")
	cache.Record(entries, "publish:bff", scopedFingerprint(opts.Config, pythonArtifactFingerprint(root, "bff")), "")
	if err := cache.Save(opts.Config.PublishCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PUBLISH_APPS", "web-shell")
	if code := PublishAll(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
}

func TestPublishWebWithStorage(t *testing.T) {
	t.Setenv("MFE_STORAGE_ACCOUNT", "stmock")
	t.Setenv("PUBLISH_APPS", "web-shell")
	opts, buf := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "primaryEndpoints.web"):
			return az.Result{Stdout: "https://web.example.com/\n"}
		case strings.Contains(joined, "staticwebapp secrets"):
			return az.Result{Stdout: "token-123\n"}
		case strings.Contains(joined, "staticwebapp show"):
			return az.Result{Stdout: "westeurope\n"}
		case strings.Contains(joined, "account show"):
			return az.Result{Stdout: "sub-id\n"}
		}
		return az.Result{}
	})
	opts.Config.Environment = "test"
	shellDist := filepath.Join(opts.Config.Root, "dist", "apps", "web-shell", "browser")
	writeFile(t, filepath.Join(shellDist, "federation.manifest.prod.json"), `{"mfe1":"__REMOTES_BASE_URL__/mfe1"}`)
	outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff-mw-dev"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	manifest, err := os.ReadFile(filepath.Join(shellDist, "federation.manifest.json"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(manifest), "https://web.example.com/remotes/mfe1") {
		t.Fatalf("manifest = %s", manifest)
	}
	var linked bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 2 && cmd.Args[0] == "staticwebapp" && cmd.Args[1] == "backends" {
			linked = true
			if !strings.Contains(strings.Join(cmd.Args, " "), "bff-mw-dev") {
				t.Fatalf("args = %v", cmd.Args)
			}
		}
	}
	if !linked {
		t.Fatal("BFF backend was not linked")
	}
}

func TestPrepareWebDeploymentDevNoIndexIsolation(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	source := seedWebShellDist(t, t.TempDir())
	writeFile(t, filepath.Join(source, "assets", "app.js"), "console.log('ok')")

	deployDir, cleanup, err := prepareWebDeployment(opts, source)
	if err != nil {
		t.Fatalf("prepareWebDeployment: %v", err)
	}
	if deployDir == source {
		t.Fatal("dev deployment mutated the source build directory")
	}
	stagedRobots, err := os.ReadFile(filepath.Join(deployDir, "robots.txt"))
	if err != nil {
		t.Fatal(err)
	}
	if string(stagedRobots) != devRobotsPolicy {
		t.Fatalf("staged dev robots policy = %q", stagedRobots)
	}
	stagedIndex, err := os.ReadFile(filepath.Join(deployDir, "index.html"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(stagedIndex), devNoIndexMeta) {
		t.Fatalf("staged dev index missing noindex meta: %s", stagedIndex)
	}
	stagedConfig, err := os.ReadFile(filepath.Join(deployDir, "staticwebapp.config.json"))
	if err != nil {
		t.Fatal(err)
	}
	var config map[string]any
	if err := json.Unmarshal(stagedConfig, &config); err != nil {
		t.Fatal(err)
	}
	headers, _ := config["globalHeaders"].(map[string]any)
	if headers["X-Robots-Tag"] != "noindex, nofollow" || headers["Cache-Control"] != "no-cache, must-revalidate" {
		t.Fatalf("staged dev headers = %#v", headers)
	}
	if _, err := os.Stat(filepath.Join(deployDir, "assets", "app.js")); err != nil {
		t.Fatalf("staged asset missing: %v", err)
	}

	sourceRobots, err := os.ReadFile(filepath.Join(source, "robots.txt"))
	if err != nil {
		t.Fatal(err)
	}
	if string(sourceRobots) == devRobotsPolicy {
		t.Fatal("source build robots policy was mutated by dev staging")
	}
	sourceIndex, err := os.ReadFile(filepath.Join(source, "index.html"))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(sourceIndex), "noindex") {
		t.Fatal("source build index was mutated by dev staging")
	}
	sourceConfig, err := os.ReadFile(filepath.Join(source, "staticwebapp.config.json"))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(sourceConfig), "X-Robots-Tag") {
		t.Fatal("source build config was mutated by dev staging")
	}

	cleanup()
	if _, err := os.Stat(deployDir); !os.IsNotExist(err) {
		t.Fatalf("staging directory not cleaned up: %v", err)
	}
}

func TestPrepareWebDeploymentNonDevPreservesProductionPolicy(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	opts.Config.Environment = "staging"
	source := seedWebShellDist(t, t.TempDir())
	deployDir, cleanup, err := prepareWebDeployment(opts, source)
	if err != nil {
		t.Fatalf("prepareWebDeployment: %v", err)
	}
	defer cleanup()
	robots, err := os.ReadFile(filepath.Join(deployDir, "robots.txt"))
	if err != nil {
		t.Fatal(err)
	}
	if string(robots) != "User-agent: *\nAllow: /$\nDisallow: /\n" {
		t.Fatalf("non-dev robots policy changed: %q", robots)
	}
	index, err := os.ReadFile(filepath.Join(deployDir, "index.html"))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(index), "noindex") {
		t.Fatalf("non-dev index received dev noindex meta: %s", index)
	}
	config, err := os.ReadFile(filepath.Join(deployDir, "staticwebapp.config.json"))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(config), "X-Robots-Tag") {
		t.Fatalf("non-dev config received dev noindex header: %s", config)
	}
}

func TestPrepareWebDeploymentDryRunAndErrors(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	source := seedWebShellDist(t, t.TempDir())
	opts.Log.SetDryRun(true)
	deployDir, cleanup, err := prepareWebDeployment(opts, source)
	if err != nil || deployDir != source {
		t.Fatalf("dry-run deployDir=%q err=%v", deployDir, err)
	}
	cleanup()
	opts.Log.SetDryRun(false)

	if _, _, err := prepareWebDeployment(opts, filepath.Join(t.TempDir(), "missing")); err == nil || !strings.Contains(err.Error(), "stage web shell output") {
		t.Fatalf("missing source err = %v", err)
	}
	notDir := filepath.Join(t.TempDir(), "file")
	writeFile(t, notDir, "x")
	if _, _, err := prepareWebDeployment(opts, notDir); err == nil || !strings.Contains(err.Error(), "not a directory") {
		t.Fatalf("non-directory source err = %v", err)
	}

	badIndexRoot := t.TempDir()
	writeFile(t, filepath.Join(badIndexRoot, "index.html"), "<html><body>no head</body></html>")
	writeFile(t, filepath.Join(badIndexRoot, "robots.txt"), "prod")
	writeFile(t, filepath.Join(badIndexRoot, "staticwebapp.config.json"), "{}")
	if _, _, err := prepareWebDeployment(opts, badIndexRoot); err == nil || !strings.Contains(err.Error(), "missing </head>") {
		t.Fatalf("invalid index err = %v", err)
	}

	badConfigRoot := t.TempDir()
	writeFile(t, filepath.Join(badConfigRoot, "index.html"), "<html><head></head></html>")
	writeFile(t, filepath.Join(badConfigRoot, "robots.txt"), "prod")
	writeFile(t, filepath.Join(badConfigRoot, "staticwebapp.config.json"), "{not-json")
	if _, _, err := prepareWebDeployment(opts, badConfigRoot); err == nil || !strings.Contains(err.Error(), "parse web shell staticwebapp.config.json") {
		t.Fatalf("invalid config err = %v", err)
	}

	robotsDirRoot := t.TempDir()
	writeFile(t, filepath.Join(robotsDirRoot, "index.html"), "<html><head></head></html>")
	if err := os.MkdirAll(filepath.Join(robotsDirRoot, "robots.txt"), 0o755); err != nil {
		t.Fatal(err)
	}
	if _, _, err := prepareWebDeployment(opts, robotsDirRoot); err == nil || !strings.Contains(err.Error(), "write dev robots policy") {
		t.Fatalf("robots write failure err = %v", err)
	}

	configDirRoot := t.TempDir()
	writeFile(t, filepath.Join(configDirRoot, "index.html"), "<html><head></head></html>")
	writeFile(t, filepath.Join(configDirRoot, "robots.txt"), "prod")
	if err := os.MkdirAll(filepath.Join(configDirRoot, "staticwebapp.config.json"), 0o755); err != nil {
		t.Fatal(err)
	}
	if _, _, err := prepareWebDeployment(opts, configDirRoot); err == nil || !strings.Contains(err.Error(), "read web shell staticwebapp.config.json") {
		t.Fatalf("config read failure err = %v", err)
	}

	noConfigRoot := t.TempDir()
	writeFile(t, filepath.Join(noConfigRoot, "index.html"), "<html><head></head></html>")
	writeFile(t, filepath.Join(noConfigRoot, "robots.txt"), "prod")
	noConfigDir, cleanupNoConfig, err := prepareWebDeployment(opts, noConfigRoot)
	if err != nil {
		t.Fatalf("missing config should be created: %v", err)
	}
	createdConfig, err := os.ReadFile(filepath.Join(noConfigDir, "staticwebapp.config.json"))
	if err != nil {
		cleanupNoConfig()
		t.Fatal(err)
	}
	cleanupNoConfig()
	if !strings.Contains(string(createdConfig), `"X-Robots-Tag": "noindex, nofollow"`) {
		t.Fatalf("created config = %s", createdConfig)
	}

	readOnlyIndex := filepath.Join(t.TempDir(), "index.html")
	writeFile(t, readOnlyIndex, "<html><head></head></html>")
	if err := os.Chmod(readOnlyIndex, 0o444); err != nil {
		t.Fatal(err)
	}
	if err := injectNoIndexMeta(readOnlyIndex); err == nil || !strings.Contains(err.Error(), "write dev noindex meta tag") {
		t.Fatalf("index write failure err = %v", err)
	}

	readOnlyConfig := filepath.Join(t.TempDir(), "staticwebapp.config.json")
	writeFile(t, readOnlyConfig, `{"globalHeaders":{}}`)
	if err := os.Chmod(readOnlyConfig, 0o444); err != nil {
		t.Fatal(err)
	}
	if err := addNoIndexHeader(readOnlyConfig); err == nil || !strings.Contains(err.Error(), "write dev noindex header") {
		t.Fatalf("config write failure err = %v", err)
	}
}

func TestPublishWebShellDevDeployUsesIsolatedNoIndexCopy(t *testing.T) {
	var deployedDir string
	opts, buf := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "staticwebapp secrets") {
			return az.Result{Stdout: "token-123\n"}
		}
		if cmd.Name == "npx" && strings.Contains(joined, "static-web-apps-cli") {
			deployedDir = cmd.Args[3]
		}
		return az.Result{}
	})
	t.Setenv("PUBLISH_APPS", "web-shell")
	source := filepath.Join(opts.Config.Root, "dist", "apps", "web-shell", "browser")
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if deployedDir == "" || deployedDir == source {
		t.Fatalf("deployedDir = %q, source = %q", deployedDir, source)
	}
	if _, err := os.Stat(deployedDir); !os.IsNotExist(err) {
		t.Fatalf("staged deployment directory was not cleaned up: %v", err)
	}
	sourceRobots, err := os.ReadFile(filepath.Join(source, "robots.txt"))
	if err != nil {
		t.Fatal(err)
	}
	if string(sourceRobots) == devRobotsPolicy {
		t.Fatal("dev deploy mutated source build robots policy")
	}
	sourceConfig, err := os.ReadFile(filepath.Join(source, "staticwebapp.config.json"))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(sourceConfig), "X-Robots-Tag") {
		t.Fatal("dev deploy mutated source build config")
	}
}

func TestPublishWebShellDevStagedContent(t *testing.T) {
	var stagedRobots, stagedIndex, stagedConfig string
	opts, buf := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "staticwebapp secrets") {
			return az.Result{Stdout: "token-123\n"}
		}
		if cmd.Name == "npx" && strings.Contains(joined, "static-web-apps-cli") {
			dir := cmd.Args[3]
			robots, _ := os.ReadFile(filepath.Join(dir, "robots.txt"))
			index, _ := os.ReadFile(filepath.Join(dir, "index.html"))
			config, _ := os.ReadFile(filepath.Join(dir, "staticwebapp.config.json"))
			stagedRobots, stagedIndex, stagedConfig = string(robots), string(index), string(config)
		}
		return az.Result{}
	})
	t.Setenv("PUBLISH_APPS", "web-shell")
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if stagedRobots != devRobotsPolicy {
		t.Fatalf("staged robots = %q", stagedRobots)
	}
	if !strings.Contains(stagedIndex, devNoIndexMeta) {
		t.Fatalf("staged index missing meta: %s", stagedIndex)
	}
	if !strings.Contains(stagedConfig, `"X-Robots-Tag": "noindex, nofollow"`) {
		t.Fatalf("staged config missing header: %s", stagedConfig)
	}
}

func TestWaitForStorageAccess(t *testing.T) {
	t.Run("eventually available", func(t *testing.T) {
		calls := 0
		opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "container list") {
				calls++
				if calls >= 2 {
					return az.Result{}
				}
				return az.Result{ExitCode: 1}
			}
			return az.Result{}
		})
		if !waitForStorageAccess(context.Background(), opts, "st", time.Second, time.Millisecond) {
			t.Fatal("expected access after retries")
		}
		if calls < 2 {
			t.Fatalf("calls = %d", calls)
		}
	})
	t.Run("times out", func(t *testing.T) {
		opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{ExitCode: 1} })
		if waitForStorageAccess(context.Background(), opts, "st", 0, time.Millisecond) {
			t.Fatal("expected timeout")
		}
	})
	t.Run("skips outside dev", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		opts.Config.Environment = "test"
		if !waitForStorageAccess(context.Background(), opts, "st", 0, time.Millisecond) {
			t.Fatal("should skip outside dev")
		}
	})
	t.Run("skips without storage", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		if !waitForStorageAccess(context.Background(), opts, "", 0, time.Millisecond) {
			t.Fatal("should skip without storage")
		}
	})
}

func TestEnsureStorageAccess(t *testing.T) {
	t.Setenv("DEPLOYMENT_SP_OBJECT_ID", "sp-oid")
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "storage account show"):
			return az.Result{Stdout: "/scope\n"}
		case strings.Contains(joined, "ad signed-in-user"):
			return az.Result{Stdout: "user-oid\n"}
		}
		return az.Result{}
	})
	ensureStorageAccess(context.Background(), opts, "st")
	grants := 0
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 1 && cmd.Args[0] == "role" && cmd.Args[1] == "assignment" {
			grants++
		}
	}
	if grants != 2 {
		t.Fatalf("grants = %d", grants)
	}
}

func contains(values []string, want string) bool {
	for _, value := range values {
		if value == want {
			return true
		}
	}
	return false
}
