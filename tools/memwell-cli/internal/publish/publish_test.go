package publish

import (
	"bytes"
	"context"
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
	cfg := config.FromEnv(t.TempDir(), map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub", "REGISTRY": config.RegistryModeACR,
	})
	return Options{
		Config:   cfg,
		Log:      logger,
		Az:       &az.Fake{Handler: h},
		LookPath: func(string) bool { return true },
		Now:      func() time.Time { return time.Date(2026, 12, 19, 10, 30, 0, 0, time.UTC) },
		Sleep:    func(time.Duration) {},
		Tag:      "latest",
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

func writeContainer(t *testing.T, root, name, manifest string) {
	t.Helper()
	dir := filepath.Join(root, "services", name)
	writeFile(t, filepath.Join(dir, "container.json"), manifest)
	writeFile(t, filepath.Join(dir, "Dockerfile"), "FROM scratch")
}

func TestNormalizeManifest(t *testing.T) {
	value := func(s string) *string { return &s }
	tests := []struct {
		name   string
		fields manifestFields
		want   [6]string
	}{
		{"defaults", manifestFields{}, [6]string{"api", ".", "Dockerfile", "-", "", ""}},
		{"explicit", manifestFields{
			Image: value("mw/api"), Context: value("src"), Dockerfile: value("Dockerfile.api"),
			AppRole: value("api"), HealthPath: value("/health"), BrunoVar: value("api_url"),
		}, [6]string{"mw/api", "src", "Dockerfile.api", "api", "/health", "api_url"}},
		{"empty values fall back", manifestFields{
			Image: value(""), Context: value(""), Dockerfile: value(""), AppRole: value(""),
		}, [6]string{"api", ".", "Dockerfile", "", "", ""}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			image, context, dockerfile, appRole, health, bruno := normalizeManifest(tt.fields, "api")
			got := [6]string{image, context, dockerfile, appRole, health, bruno}
			if got != tt.want {
				t.Fatalf("got %v, want %v", got, tt.want)
			}
		})
	}
}

func TestCollectContainers(t *testing.T) {
	t.Run("valid", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		writeContainer(t, opts.Config.Root, "api", `{"image":"mw/api","appRole":"api"}`)
		set, ok := collectContainers(opts, nil)
		if !ok || len(set.Entries) != 1 {
			t.Fatalf("ok=%t entries=%v", ok, set)
		}
		if set.Entries[0].Image != "mw/api" || set.Entries[0].AppRole != "api" {
			t.Fatalf("entry = %+v", set.Entries[0])
		}
	})

	t.Run("only filter", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		writeContainer(t, opts.Config.Root, "api", `{}`)
		writeContainer(t, opts.Config.Root, "worker", `{}`)
		set, ok := collectContainers(opts, []string{"worker"})
		if !ok || len(set.Entries) != 1 || set.Entries[0].Name != "worker" {
			t.Fatalf("ok=%t entries=%+v", ok, set)
		}
	})

	t.Run("only matches nothing", func(t *testing.T) {
		opts, buf := newPublishOptions(t, nil)
		writeContainer(t, opts.Config.Root, "api", `{}`)
		if _, ok := collectContainers(opts, []string{"nope"}); ok {
			t.Fatal("expected failure")
		}
		if !strings.Contains(buf.String(), "No container matched") {
			t.Fatalf("output = %q", buf.String())
		}
	})

	t.Run("no manifests", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		if _, ok := collectContainers(opts, nil); ok {
			t.Fatal("expected failure")
		}
	})

	t.Run("invalid json", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		writeContainer(t, opts.Config.Root, "api", "{not json")
		if _, ok := collectContainers(opts, nil); ok {
			t.Fatal("expected failure")
		}
	})

	t.Run("duplicate image", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		writeContainer(t, opts.Config.Root, "api", `{"image":"same"}`)
		writeContainer(t, opts.Config.Root, "worker", `{"image":"same"}`)
		if _, ok := collectContainers(opts, nil); ok {
			t.Fatal("expected failure")
		}
	})

	t.Run("invalid fields", func(t *testing.T) {
		for _, manifest := range []string{
			`{"image":"Bad Image"}`,
			`{"appRole":"Bad Role"}`,
			`{"healthPath":"nope"}`,
			`{"brunoVar":"1bad"}`,
		} {
			opts, _ := newPublishOptions(t, nil)
			writeContainer(t, opts.Config.Root, "api", manifest)
			if _, ok := collectContainers(opts, nil); ok {
				t.Fatalf("expected failure for %s", manifest)
			}
		}
	})

	t.Run("context escapes root", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		writeContainer(t, opts.Config.Root, "api", `{"context":"../../.."}`)
		if _, ok := collectContainers(opts, nil); ok {
			t.Fatal("expected failure")
		}
	})

	t.Run("missing dockerfile", func(t *testing.T) {
		opts, _ := newPublishOptions(t, nil)
		dir := filepath.Join(opts.Config.Root, "services", "api")
		writeFile(t, filepath.Join(dir, "container.json"), `{}`)
		if _, ok := collectContainers(opts, nil); ok {
			t.Fatal("expected failure")
		}
	})
}

func TestBrunoSetVar(t *testing.T) {
	path := filepath.Join(t.TempDir(), "dev.yml")
	writeFile(t, path, "vars:\n  - name: api_url\n    value: http://old\n  - name: other\n    value: keep\n")
	if !brunoSetVar(path, "api_url", "https://new") {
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

func TestPublishContainersList(t *testing.T) {
	opts, buf := newPublishOptions(t, nil)
	writeContainer(t, opts.Config.Root, "api", `{"appRole":"api","healthPath":"/health"}`)
	opts.ListOnly = true
	if code := PublishContainers(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, want := range []string{"Discovered 1 container(s): api", "ca-mw-dev-api", "/health"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	if len(opts.Az.(*az.Fake).Ran()) != 0 {
		t.Fatal("list mode should not run commands")
	}
}

func TestPublishContainersDryRun(t *testing.T) {
	opts, buf := newPublishOptions(t, nil)
	writeContainer(t, opts.Config.Root, "api", `{}`)
	opts.Log.SetDryRun(true)
	if code := PublishContainers(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "az acr build -r acrmw --file Dockerfile -t api:latest -t api:dev-20261219-103000-publish .") {
		t.Fatalf("output = %s", buf.String())
	}
	if len(opts.Az.(*az.Fake).Ran()) != 0 {
		t.Fatal("dry run should not execute")
	}
}

func TestPublishContainersBuild(t *testing.T) {
	opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
	writeContainer(t, opts.Config.Root, "api", `{}`)
	if code := PublishContainers(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var builds int
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 2 && cmd.Args[0] == "acr" && cmd.Args[1] == "build" {
			builds++
			if cmd.Dir != filepath.Join(opts.Config.Root, "services", "api") {
				t.Fatalf("build dir = %s", cmd.Dir)
			}
		}
	}
	if builds != 1 {
		t.Fatalf("builds = %d", builds)
	}
}

func newGHCRPublishOptions(t *testing.T, h func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	opts, buf := newPublishOptions(t, h)
	opts.Config = config.FromEnv(opts.Config.Root, map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub",
		"GITHUB_REPOSITORY": "owner/repo", "GHCR_TOKEN": "super-secret-token",
	})
	return opts, buf
}

func TestPublishContainersGHCR(t *testing.T) {
	opts, buf := newGHCRPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
	writeContainer(t, opts.Config.Root, "api", `{}`)
	if code := PublishContainers(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	var login, build, pushes int
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "super-secret-token") {
			t.Fatalf("token leaked into command args: %v", cmd.Args)
		}
		switch {
		case cmd.Name == "docker" && len(cmd.Args) > 1 && cmd.Args[0] == "login":
			login++
			if cmd.Stdin != "super-secret-token" || !strings.Contains(joined, "ghcr.io") || !strings.Contains(joined, "--username owner") {
				t.Fatalf("login = %+v", cmd)
			}
		case cmd.Name == "docker" && len(cmd.Args) > 0 && cmd.Args[0] == "build":
			build++
			if !strings.Contains(joined, "-t ghcr.io/owner/api:latest") ||
				!strings.Contains(joined, "-t ghcr.io/owner/api:dev-20261219-103000-publish") {
				t.Fatalf("build args = %v", cmd.Args)
			}
			if cmd.Dir != filepath.Join(opts.Config.Root, "services", "api") {
				t.Fatalf("build dir = %s", cmd.Dir)
			}
		case cmd.Name == "docker" && len(cmd.Args) > 0 && cmd.Args[0] == "push":
			pushes++
			if !strings.HasPrefix(cmd.Args[1], "ghcr.io/owner/api:") {
				t.Fatalf("push args = %v", cmd.Args)
			}
		}
	}
	if login != 1 || build != 1 || pushes != 2 {
		t.Fatalf("login=%d build=%d pushes=%d", login, build, pushes)
	}
	if strings.Contains(buf.String(), "super-secret-token") {
		t.Fatalf("token leaked into logs: %s", buf.String())
	}
}

func TestPublishContainersGHCRDryRunAndMissingToken(t *testing.T) {
	opts, buf := newGHCRPublishOptions(t, nil)
	writeContainer(t, opts.Config.Root, "api", `{}`)
	opts.Log.SetDryRun(true)
	if code := PublishContainers(context.Background(), opts); code != 0 {
		t.Fatalf("dry-run code = %d", code)
	}
	out := buf.String()
	if !strings.Contains(out, "docker login ghcr.io -u owner --password-stdin") ||
		!strings.Contains(out, "ghcr.io/owner/api:latest") {
		t.Fatalf("dry-run output = %s", out)
	}
	if strings.Contains(out, "super-secret-token") {
		t.Fatalf("dry-run leaked token: %s", out)
	}
	if len(opts.Az.(*az.Fake).Ran()) != 0 {
		t.Fatal("dry-run executed commands")
	}

	opts.Log.SetDryRun(false)
	opts.Config.GHCRToken = ""
	if code := PublishContainers(context.Background(), opts); code != 1 {
		t.Fatalf("missing token code = %d", code)
	}
	if !strings.Contains(buf.String(), "GHCR_TOKEN or GITHUB_TOKEN is required") {
		t.Fatalf("output = %s", buf.String())
	}
}

func TestUpdateContainerAppsGHCR(t *testing.T) {
	opts, buf := newGHCRPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group show"):
			return az.Result{Stdout: "Succeeded\n"}
		case strings.Contains(joined, "containerapp show"):
			return az.Result{Stdout: "app.example.com\n"}
		}
		return az.Result{}
	})
	writeContainer(t, opts.Config.Root, "api", `{"appRole":"api","healthPath":"/health"}`)
	opts.UpdateApps = true
	if code := PublishContainers(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	var registrySet, updated bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := strings.Join(cmd.Args, " ")
		if len(cmd.Args) > 2 && cmd.Args[0] == "containerapp" && cmd.Args[1] == "registry" && cmd.Args[2] == "set" {
			registrySet = true
			if !strings.Contains(joined, "--server ghcr.io") || !strings.Contains(joined, "--username owner") ||
				!strings.Contains(joined, "--password super-secret-token") {
				t.Fatalf("registry set args = %v", cmd.Args)
			}
		}
		if len(cmd.Args) > 1 && cmd.Args[0] == "containerapp" && cmd.Args[1] == "update" {
			updated = true
			if !strings.Contains(joined, "--image ghcr.io/owner/api:dev-20261219-103000-publish") {
				t.Fatalf("update args = %v", cmd.Args)
			}
		}
	}
	if !registrySet || !updated {
		t.Fatalf("registrySet=%t updated=%t", registrySet, updated)
	}
	if strings.Contains(buf.String(), "super-secret-token") {
		t.Fatalf("token leaked into logs: %s", buf.String())
	}
}

func TestFetchDeploymentInfoGHCR(t *testing.T) {
	opts, _ := newGHCRPublishOptions(t, func(cmd az.Command) az.Result {
		if cmd.Args[0] == "acr" {
			t.Fatal("GHCR must not query ACR")
		}
		return az.Result{}
	})
	info, ok := fetchDeploymentInfo(context.Background(), opts)
	if !ok || info != "ghcr.io/owner" {
		t.Fatalf("info=%q ok=%t", info, ok)
	}
}

func TestPublishContainersBuildFailure(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		if len(cmd.Args) > 1 && cmd.Args[0] == "acr" {
			return az.Result{ExitCode: 5}
		}
		return az.Result{}
	})
	writeContainer(t, opts.Config.Root, "api", `{}`)
	if code := PublishContainers(context.Background(), opts); code != 5 {
		t.Fatalf("code = %d", code)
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
	writeFile(t, filepath.Join(root, "backends", "functions", "MemoryWell.Functions.csproj"), "<Project />")
	writeFile(t, filepath.Join(root, "backends", "functions", "local.settings.json"), `{"IsEncrypted":false,"Values":{"FUNCTIONS_WORKER_RUNTIME":"dotnet-isolated"}}`)
	writeFile(t, filepath.Join(root, "bruno", "environments", "dev.yml"), "vars:\n  - name: fns_url\n    value: old\n")

	if code := PublishFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var published bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if cmd.Name == "func" && cmd.Args[0] == "azure" {
			published = true
			if cmd.Dir != filepath.Join(root, "backends", "functions") {
				t.Fatalf("func dir = %s", cmd.Dir)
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
	writeFile(t, filepath.Join(root, "backends", "functions", "MemoryWell.Functions.csproj"), "<Project />")
	fingerprint := cache.DirFingerprint(filepath.Join(root, "backends", "functions"))
	entries := map[string]cache.Entry{}
	cache.Record(entries, "publish:functions", fingerprint, "")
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
	writeFile(t, filepath.Join(opts.Config.Root, "backends", "functions", "MemoryWell.Functions.csproj"), "<Project />")
	if code := PublishFunctions(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
}

func TestPublishBFF(t *testing.T) {
	t.Run("publishes", func(t *testing.T) {
		opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
		outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff-mw-dev"}}
		if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		writeFile(t, filepath.Join(opts.Config.Root, "bffs", "web-bff", "local.settings.json"), "{}")
		if code := PublishBFF(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
		ran := opts.Az.(*az.Fake).Ran()
		if len(ran) == 0 || ran[len(ran)-1].Name != "func" {
			t.Fatalf("ran = %+v", ran)
		}
	})

	t.Run("env fallback", func(t *testing.T) {
		opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
		t.Setenv("BFF_FUNCTION_APP_NAME", "bff-env")
		writeFile(t, filepath.Join(opts.Config.Root, "bffs", "web-bff", "local.settings.json"), "{}")
		if code := PublishBFF(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
	})

	t.Run("missing app name", func(t *testing.T) {
		opts, buf := newPublishOptions(t, nil)
		writeFile(t, filepath.Join(opts.Config.Root, "bffs", "web-bff", "local.settings.json"), "{}")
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
		writeFile(t, filepath.Join(opts.Config.Root, "bffs", "web-bff", "local.settings.json"), "{}")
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
	opts.Config.Environment = "test" // skip storage role grants/waits
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var built, uploaded bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := strings.Join(cmd.Args, " ")
		if cmd.Name == "pnpm" && strings.Contains(joined, "web-dashboard") {
			built = true
			if !contains(cmd.Env, "CI=true") {
				t.Fatalf("missing CI env: %v", cmd.Env)
			}
		}
		if cmd.Name == "az" && strings.Contains(joined, "upload-batch") {
			uploaded = true
			if !strings.Contains(joined, "remotes/web-dashboard") {
				t.Fatalf("args = %s", joined)
			}
		}
	}
	if !built || !uploaded {
		t.Fatalf("built=%t uploaded=%t", built, uploaded)
	}
}

func TestUpdateContainerApps(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group show"):
			return az.Result{Stdout: "Succeeded\n"}
		case strings.Contains(joined, "containerapp show"):
			return az.Result{Stdout: "app.example.com\n"}
		case strings.Contains(joined, "acr show"):
			return az.Result{Stdout: "acrmw.azurecr.io\n"}
		}
		return az.Result{}
	})
	writeContainer(t, opts.Config.Root, "api", `{"appRole":"api","healthPath":"/health","brunoVar":"api_url"}`)
	writeFile(t, filepath.Join(opts.Config.Root, "bruno", "environments", "dev.yml"), "vars:\n  - name: api_url\n    value: old\n")
	opts.UpdateApps = true
	if code := PublishContainers(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var updated bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 1 && cmd.Args[0] == "containerapp" && cmd.Args[1] == "update" {
			updated = true
			if !strings.Contains(strings.Join(cmd.Args, " "), "--image acrmw.azurecr.io/api:") {
				t.Fatalf("args = %v", cmd.Args)
			}
		}
	}
	if !updated {
		t.Fatal("container app not updated")
	}
	bruno, _ := os.ReadFile(filepath.Join(opts.Config.Root, "bruno", "environments", "dev.yml"))
	if !strings.Contains(string(bruno), "https://app.example.com") {
		t.Fatalf("bruno = %s", bruno)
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
}

func TestPublishAllFlow(t *testing.T) {
	opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
	root := opts.Config.Root
	writeContainer(t, root, "api", `{}`)
	writeFile(t, filepath.Join(root, "backends", "functions", "MemoryWell.Functions.csproj"), "<Project />")
	writeFile(t, filepath.Join(root, "bffs", "web-bff", "local.settings.json"), "{}")
	outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff-mw-dev"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	entries := map[string]cache.Entry{}
	cache.Record(entries, "publish:functions", cache.DirFingerprint(filepath.Join(root, "backends", "functions")), "")
	cache.Record(entries, "publish:bff", cache.DirFingerprint(filepath.Join(root, "bffs", "web-bff")), "")
	if err := cache.Save(opts.Config.PublishCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PUBLISH_APPS", "web-shell")
	if code := PublishAll(context.Background(), opts); code != 0 {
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
		{"group deleting", func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
				return az.Result{Stdout: "Deleting\n"}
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
			writeFile(t, filepath.Join(root, "backends", "functions", "MemoryWell.Functions.csproj"), "<Project />")
			writeFile(t, filepath.Join(root, "backends", "functions", "local.settings.json"), "{}")
			if code := PublishFunctions(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d", code)
			}
		})
	}
}

func TestPublishFunctionsMissingCsproj(t *testing.T) {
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
	writeFile(t, filepath.Join(opts.Config.Root, "backends", "functions", "local.settings.json"), "{}")
	if code := PublishFunctions(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
}

func TestPublishBFFFuncMissing(t *testing.T) {
	opts, _ := newPublishOptions(t, func(az.Command) az.Result { return az.Result{} })
	opts.LookPath = func(string) bool { return false }
	outputs := &config.Outputs{BFF: map[string]any{"functionAppName": "bff"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	writeFile(t, filepath.Join(opts.Config.Root, "bffs", "web-bff", "local.settings.json"), "{}")
	if code := PublishBFF(context.Background(), opts); code != 1 {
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

func TestFetchDeploymentInfo(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		if cmd.Args[0] == "acr" {
			return az.Result{Stdout: "acrmw.azurecr.io\n"}
		}
		return az.Result{}
	})
	if _, ok := fetchDeploymentInfo(context.Background(), opts); !ok {
		t.Fatal("expected deployment info")
	}
	opts.Config.SharedACRName = "other"
	if _, ok := fetchDeploymentInfo(context.Background(), opts); ok {
		t.Fatal("mismatched login server should fail")
	}
}

func TestUpdateOneAppBrunoMissing(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "containerapp show") {
			return az.Result{Stdout: "app.example.com\n"}
		}
		return az.Result{}
	})
	brunoPath := filepath.Join(opts.Config.Root, "missing.yml")
	entry := containerEntry{Image: "api", AppRole: "api", BrunoVar: "api_url"}
	if updateOneApp(context.Background(), opts, entry, "tag", "acrmw.azurecr.io", brunoPath) {
		t.Fatal("missing bruno file should not report an update")
	}
}

func TestPublishContainersAppRoleDash(t *testing.T) {
	opts, _ := newPublishOptions(t, func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
			return az.Result{Stdout: "Succeeded\n"}
		}
		return az.Result{}
	})
	writeContainer(t, opts.Config.Root, "api", `{"appRole":"-"}`)
	opts.UpdateApps = true
	if code := PublishContainers(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 1 && cmd.Args[0] == "containerapp" && cmd.Args[1] == "update" {
			t.Fatal("appRole '-' should not update a Container App")
		}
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
	writeFile(t, filepath.Join(root, "backends", "functions", "MemoryWell.Functions.csproj"), "<Project />")
	settings := `{"IsEncrypted":false,"Values":{"FUNCTIONS_WORKER_RUNTIME":"dotnet-isolated"}}`
	writeFile(t, filepath.Join(root, "backends", "functions", "local.settings.json"), settings)
	bruno := "vars:\n  - name: fns_url\n    value: original\n"
	writeFile(t, filepath.Join(root, "bruno", "environments", "dev.yml"), bruno)

	opts.Log.SetDryRun(true)
	if code := PublishFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if data, _ := os.ReadFile(filepath.Join(root, "backends", "functions", "local.settings.json")); string(data) != settings {
		t.Fatalf("local.settings.json was modified in dry-run: %s", data)
	}
	if data, _ := os.ReadFile(filepath.Join(root, "bruno", "environments", "dev.yml")); string(data) != bruno {
		t.Fatalf("bruno dev.yml was modified in dry-run: %s", data)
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
