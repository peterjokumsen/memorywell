// Package publish deploys MemoryWell artifacts: Python Workers, the Python
// BFF, and the web micro-frontends.
package publish

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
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
	Sleep       func(time.Duration)
	OutputsPath string
	IgnoreCache bool
	Now         func() time.Time

	nested bool
}

func (o *Options) setDefaults() {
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
}

// Run dispatches a publish target.
func Run(ctx context.Context, opts Options, target string) int {
	opts.setDefaults()
	switch target {
	case "", "all":
		return PublishAll(ctx, opts)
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
	start := opts.Now()
	opts.Log.InitCommandLog("publish-all")
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))
	functionsOpts := opts
	functionsOpts.nested = true
	bffOpts := opts
	bffOpts.nested = true
	webOpts := opts
	webOpts.nested = true
	phases := []struct {
		name string
		run  func() int
	}{
		{"functions", func() int { return PublishFunctions(ctx, functionsOpts) }},
		{"bff", func() int { return PublishBFF(ctx, bffOpts) }},
		{"web", func() int { return PublishWeb(ctx, webOpts) }},
	}
	rc := 0
	failedStep := ""
	completed := []string{}
	opts.Log.ProgressSteps(3, "Publishing all", func(p *log.Progress) {
		for _, phase := range phases {
			before := p.Fraction()
			rc = phase.run()
			if rc != 0 {
				failedStep = phase.name
				p.Fail()
				return
			}
			completed = append(completed, phase.name)
			if p.Fraction() <= before+1e-9 {
				p.Advance()
			}
		}
	})
	if rc != 0 {
		reportPublishFailure(opts, "publish all", rc, completed, failedStep, start)
		return rc
	}
	opts.Log.Success("All publishes completed successfully.")
	return 0
}

func reportPublishFailure(opts Options, command string, rc int, completed []string, failedStep string, start time.Time) {
	opts.Log.Error(fmt.Sprintf(
		"Publishing failed (%s; exit code: %d; elapsed: %s).",
		command, rc, deployDuration(opts.Now().Sub(start)),
	))
	opts.Log.Error("Failed step: " + failedStep)
	if len(completed) == 0 {
		opts.Log.Warn("No steps completed successfully before failure.")
	} else {
		opts.Log.Success("Steps completed successfully before failure:")
		for _, step := range completed {
			opts.Log.Success("  - " + step)
		}
	}
	opts.Log.Warn("Next step: inspect the failure details above and the full log, fix the cause, then retry the failed publish step.")
	if path := opts.Log.RunLogPath(); path != "" {
		opts.Log.Info("Full log: " + path)
	} else {
		opts.Log.Warn("Full log: unavailable (run logging was not initialized)")
	}
}

func deployDuration(d time.Duration) string {
	if d < 0 {
		d = 0
	}
	return d.Round(time.Millisecond).String()
}

func loadOutputs(opts Options, path string) (*config.Outputs, error) {
	outputs, err := config.LoadOutputs(path)
	if err != nil {
		return nil, err
	}
	if err := outputs.ValidateProvenance(opts.Config, path); err != nil {
		return nil, err
	}
	return outputs, nil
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
	return cache.Skip(cache.Load(o.Config.PublishCachePath()), unit, scopedFingerprint(o.Config, fingerprint), false)
}

func scopedFingerprint(cfg config.Config, fingerprint string) string {
	return cache.HashText(cfg.SubscriptionID + "\x00" + cfg.BaseName + "\x00" + cfg.Environment + "\x00" + cfg.Profile().Name + "\x00" + fingerprint)
}

func (o Options) recordSuccess(unit, fingerprint string) {
	if o.Log.DryRun() {
		return
	}
	path := o.Config.PublishCachePath()
	entries := cache.Load(path)
	cache.Record(entries, unit, scopedFingerprint(o.Config, fingerprint), "")
	if err := cache.Save(path, entries); err != nil {
		o.Log.Warn("Could not save publish cache; success was not recorded: " + err.Error())
	}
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

var hostPattern = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]$`)

func parseHTTPSURL(raw string) (*url.URL, error) {
	parsed, err := url.Parse(raw)
	if err != nil {
		return nil, err
	}
	host := parsed.Hostname()
	if parsed.Scheme != "https" || host == "" || strings.ContainsAny(host, "/?#@") || !hostPattern.MatchString(host) {
		return nil, fmt.Errorf("unsafe URL: %s", raw)
	}
	return parsed, nil
}

func fileExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}

func trim(value string) string { return strings.TrimSpace(value) }
