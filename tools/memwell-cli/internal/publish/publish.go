// Package publish deploys MemoryWell artifacts: container images, .NET
// Functions, the BFF, and the web micro-frontends.
package publish

import (
	"context"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	flagName          = "--name"
	flagQuery         = "--query"
	flagResourceGroup = "--resource-group"
	flagAccountName   = "--account-name"
	flagAuthMode      = "--auth-mode"
	webBffDir         = "web-bff"
	webShellApp       = "web-shell"
)

// HTTPDoer issues health-check requests; *http.Client satisfies it.
type HTTPDoer interface {
	Do(req *http.Request) (*http.Response, error)
}

// Options are the dependencies and flags for one publish invocation.
type Options struct {
	Config      config.Config
	Log         *log.Logger
	Az          az.Runner
	HTTP        HTTPDoer
	LookPath    func(string) bool
	Now         func() time.Time
	Sleep       func(time.Duration)
	Stdin       io.Reader
	Tag         string
	UpdateApps  bool
	Only        []string
	ListOnly    bool
	OutputsPath string
	IgnoreCache bool
}

func (o *Options) setDefaults() {
	if o.Tag == "" {
		o.Tag = "latest"
	}
	if o.HTTP == nil {
		o.HTTP = &http.Client{Timeout: 10 * time.Second}
	}
	if o.LookPath == nil {
		o.LookPath = az.Which
	}
	if o.Now == nil {
		o.Now = time.Now
	}
	if o.Sleep == nil {
		o.Sleep = time.Sleep
	}
	if o.Stdin == nil {
		o.Stdin = os.Stdin
	}
}

// Run dispatches a publish target.
func Run(ctx context.Context, opts Options, target string) int {
	opts.setDefaults()
	switch target {
	case "", "all":
		return PublishAll(ctx, opts)
	case "containers":
		return PublishContainers(ctx, opts)
	case "functions":
		return PublishFunctions(ctx, opts)
	case "bff":
		return PublishBFF(ctx, opts)
	case "web":
		return PublishWeb(ctx, opts)
	default:
		opts.Log.Error("Unknown publish target: " + target)
		return 2
	}
}

// PublishAll runs every publish flow in order.
func PublishAll(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("publish-all")
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))
	containers := opts
	containers.Tag, containers.UpdateApps = "latest", true
	steps := []struct {
		label string
		run   func() int
	}{
		{"Publishing containers...", func() int { return PublishContainers(ctx, containers) }},
		{"Publishing Functions...", func() int { return PublishFunctions(ctx, opts) }},
		{"Publishing BFF...", func() int { return PublishBFF(ctx, opts) }},
		{"Publishing web...", func() int { return PublishWeb(ctx, opts) }},
	}
	for _, step := range steps {
		opts.Log.Step(step.label)
		if rc := step.run(); rc != 0 {
			return rc
		}
	}
	opts.Log.Success("All publishes completed successfully.")
	return 0
}

func loadOutputs(opts Options, path string) *config.Outputs {
	outputs, err := config.LoadOutputs(path)
	if err != nil {
		return &config.Outputs{}
	}
	return outputs
}

// resolveOutputsPath validates --outputs: it must stay inside the repository.
func resolveOutputsPath(opts Options) (string, bool) {
	if opts.OutputsPath == "" {
		return opts.Config.OutputsPath(), true
	}
	candidate, err := filepath.Abs(opts.OutputsPath)
	if err != nil {
		opts.Log.Error("could not resolve outputs path: " + err.Error())
		return "", false
	}
	root, err := filepath.Abs(opts.Config.Root)
	if err != nil {
		opts.Log.Error("could not resolve repository root: " + err.Error())
		return "", false
	}
	defaultPath, _ := filepath.Abs(opts.Config.OutputsPath())
	if candidate != defaultPath && !strings.HasPrefix(candidate, root+string(filepath.Separator)) {
		opts.Log.Error("outputs path must be within the repository root")
		return "", false
	}
	return candidate, true
}

func (o Options) appNameForRole(role string) string {
	switch role {
	case "-":
		return ""
	case "":
		return "ca-" + o.Config.BaseName + "-" + o.Config.Environment
	default:
		return "ca-" + o.Config.BaseName + "-" + o.Config.Environment + "-" + role
	}
}

// brunoSetVar rewrites `value:` under the exact `name: <var>` entry in a Bruno
// environment.
func brunoSetVar(path, name, value string) bool {
	data, err := os.ReadFile(path)
	if err != nil {
		return false
	}
	lines := strings.SplitAfter(string(data), "\n")
	index := findValueLine(lines, name)
	if index < 0 {
		return false
	}
	indent := lines[index][:len(lines[index])-len(strings.TrimLeft(lines[index], " \t"))]
	lines[index] = indent + "value: " + value + "\n"
	return os.WriteFile(path, []byte(strings.Join(lines, "")), 0o644) == nil
}

// findValueLine locates the `value:` line belonging to the exact entry name.
func findValueLine(lines []string, name string) int {
	for i, line := range lines {
		if !isNameLine(line, name) {
			continue
		}
		for j := i + 1; j < len(lines); j++ {
			if strings.Contains(lines[j], "value:") {
				return j
			}
			if isEntryStart(lines[j]) {
				return -1
			}
		}
		return -1
	}
	return -1
}

func isNameLine(line, name string) bool {
	trimmed := strings.TrimSpace(line)
	return trimmed == "name: "+name || trimmed == "- name: "+name
}

func isEntryStart(line string) bool {
	return strings.HasPrefix(strings.TrimSpace(line), "- name:")
}

func (o Options) shouldSkip(unit, fingerprint string) bool {
	if o.IgnoreCache || o.Log.DryRun() {
		return false
	}
	return cache.Skip(cache.Load(o.Config.PublishCachePath()), unit, fingerprint, false)
}

func (o Options) recordSuccess(unit, fingerprint string) {
	if o.Log.DryRun() {
		return
	}
	entries := cache.Load(o.Config.PublishCachePath())
	cache.Record(entries, unit, fingerprint, "")
	_ = cache.Save(o.Config.PublishCachePath(), entries)
}

// waitForHealth polls an HTTPS endpoint until it responds with 2xx/3xx.
func waitForHealth(ctx context.Context, opts Options, rawURL string, maxAttempts int) bool {
	_, err := parseHTTPSURL(rawURL)
	if err != nil {
		opts.Log.Error("Refusing health check for unsafe URL: " + rawURL)
		return false
	}
	opts.Log.Step("Waiting for " + rawURL + " ...")
	for attempt := 1; attempt <= maxAttempts; attempt++ {
		request, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
		if err == nil {
			if response, err := opts.HTTP.Do(request); err == nil {
				response.Body.Close()
				if response.StatusCode >= 200 && response.StatusCode < 400 {
					opts.Log.Success("  Healthy: " + rawURL)
					return true
				}
			}
		}
		opts.Log.Warn(fmt.Sprintf("  Attempt %d/%d failed, retrying in 5s...", attempt, maxAttempts))
		opts.Sleep(5 * time.Second)
	}
	opts.Log.Error(fmt.Sprintf("Health check failed after %d attempts: %s", maxAttempts, rawURL))
	return false
}
