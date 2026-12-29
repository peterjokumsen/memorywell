package publish

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

var webRemotes = []string{
	"web-dashboard", "web-timeline", "web-capture", "web-integrations",
	"web-review", "web-admin", "web-admin-invite-claim",
}

const (
	publishWebCommand        = "publish web"
	webStepPrepare           = "prepare-web-target"
	webStepDeployShell       = "deploy-web-shell"
	webStepDeployRemotes     = "deploy-web-remotes"
	webStorageAccessTimeout  = 300 * time.Second
	webStorageAccessInterval = 15 * time.Second
	remoteFreshCacheControl  = "no-cache, must-revalidate"
	remoteImmutableCache     = "public, max-age=31536000, immutable"
	remoteHashedJSPattern    = "*????????.js"
	remoteHashedCSSPattern   = "*????????.css"
	devRobotsPolicy          = "User-agent: *\nDisallow: /\n"
	devNoIndexMeta           = `<meta name="robots" content="noindex, nofollow" />`
)

type webPublishState struct {
	opts           Options
	start          time.Time
	data           *config.Outputs
	storageAccount string
	remotesBaseURL string
	appsToDeploy   string
	rc             int
	failedStep     string
	completed      []string
}

func isDevProfile(cfg config.Config) bool {
	return cfg.Profile().Name == config.EnvironmentDev
}

func isProdProfile(cfg config.Config) bool {
	return cfg.Profile().Name == config.EnvironmentProd
}

// PublishWeb deploys the web shell and remote micro-frontends.
func PublishWeb(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("publish-web")
	state := &webPublishState{opts: opts, start: opts.Now()}
	outputsPath, ok := resolveOutputsPath(opts)
	if !ok {
		return state.reportPreflightFailure()
	}
	data, err := loadOutputs(opts, outputsPath)
	if err != nil {
		opts.Log.Error("Could not load provisioning outputs: " + err.Error())
		return state.reportPreflightFailure()
	}
	state.data = data
	state.storageAccount, state.remotesBaseURL, state.appsToDeploy = webSettings(data)
	opts.Log.ProgressSteps(3, "Publishing web", func(p *log.Progress) {
		state.run(ctx, p)
	})
	if state.rc != 0 {
		if !opts.nested {
			reportPublishFailure(opts, publishWebCommand, state.rc, state.completed, state.failedStep, state.start)
		}
		return state.rc
	}
	return 0
}

func (s *webPublishState) reportPreflightFailure() int {
	if !s.opts.nested {
		reportPublishFailure(s.opts, publishWebCommand, 1, nil, "resolve-outputs", s.start)
	}
	return 1
}

func (s *webPublishState) run(ctx context.Context, p *log.Progress) {
	if !s.prepare(ctx) {
		s.failStep(p, webStepPrepare, 1)
		return
	}
	p.Advance()
	s.completed = append(s.completed, webStepPrepare)
	if !s.publishShell(ctx, p) {
		return
	}
	s.completed = append(s.completed, webStepDeployShell)
	if rc := deployRemotes(ctx, s.opts, s.appsToDeploy, s.storageAccount); rc != 0 {
		s.failStep(p, webStepDeployRemotes, rc)
		return
	}
	p.Advance()
	s.completed = append(s.completed, webStepDeployRemotes)
	s.opts.Log.Success("Published web micro-frontends")
}

func (s *webPublishState) failStep(p *log.Progress, step string, rc int) {
	s.rc = rc
	s.failedStep = step
	p.Fail()
}

func (s *webPublishState) prepare(ctx context.Context) bool {
	nonDev := !isDevProfile(s.opts.Config)
	if nonDev && s.storageAccount == "" {
		s.opts.Log.Error("MFE storage account is required for non-dev publishing; provision foundation or set MFE_STORAGE_ACCOUNT.")
		return false
	}
	if s.storageAccount != "" && !s.ensureStorageReady(ctx, nonDev) {
		return false
	}
	s.remotesBaseURL = resolveRemotesBaseURL(ctx, s.opts, s.storageAccount, s.remotesBaseURL)
	if nonDev && s.remotesBaseURL == "" {
		s.opts.Log.Error("Remote manifest base URL could not be resolved for " + s.opts.Config.Environment + " publishing.")
		return false
	}
	return true
}

func (s *webPublishState) ensureStorageReady(ctx context.Context, nonDev bool) bool {
	ensureStorageAccess(ctx, s.opts, s.storageAccount)
	if nonDev {
		if storageDataAccessOK(ctx, s.opts, s.storageAccount) {
			return true
		}
		s.opts.Log.Error("No Entra ID data access to storage account " + s.storageAccount + "; grant the scoped deployment identity Storage Blob Data Contributor (interactive grants are disabled outside dev).")
		return false
	}
	if waitForStorageAccess(ctx, s.opts, s.storageAccount, webStorageAccessTimeout, webStorageAccessInterval) {
		return true
	}
	s.opts.Log.Error("Storage data access unavailable for " + s.storageAccount + ".")
	return false
}

func (s *webPublishState) publishShell(ctx context.Context, p *log.Progress) bool {
	if !shouldDeploy(s.appsToDeploy, webShellApp) {
		p.Skip("not selected")
		return true
	}
	if rc := deployWebShell(ctx, s.opts, s.remotesBaseURL, s.data); rc != 0 {
		s.failStep(p, webStepDeployShell, rc)
		return false
	}
	p.Advance()
	return true
}

// webSettings resolves the storage account, remotes base URL and app filter
// from the environment and provisioning outputs.
func webSettings(data *config.Outputs) (storageAccount, remotesBaseURL, appsToDeploy string) {
	storageAccount = os.Getenv("MFE_STORAGE_ACCOUNT")
	if storageAccount == "" {
		storageAccount = data.GetString("storage.storageAccountName")
	}
	if storageAccount == "" {
		storageAccount = data.GetString("foundation.storageAccountName")
	}
	remotesBaseURL = os.Getenv("REMOTES_BASE_URL")
	appsToDeploy = os.Getenv("PUBLISH_APPS")
	if appsToDeploy == "" {
		appsToDeploy = "all"
	}
	return storageAccount, remotesBaseURL, appsToDeploy
}

// resolveRemotesBaseURL derives the remotes origin from the static website
// endpoint when it was not supplied.
func resolveRemotesBaseURL(ctx context.Context, opts Options, storageAccount, remotesBaseURL string) string {
	if storageAccount == "" || remotesBaseURL != "" {
		return remotesBaseURL
	}
	opts.Az.Run(ctx, az.AZ(
		"storage", "blob", "service-properties", "update",
		flagAccountName, storageAccount, flagAuthMode, "login",
		"--static-website", "--index-document", "index.html",
	))
	result := opts.Az.Capture(ctx, az.AZ(
		"storage", "account", "show", flagName, storageAccount, flagResourceGroup, opts.Config.RGName,
		flagQuery, "primaryEndpoints.web", "-o", "tsv",
	), true)
	if endpoint := trim(result.Stdout); endpoint != "" {
		return strings.TrimSuffix(endpoint, "/") + "/remotes"
	}
	return remotesBaseURL
}

func shouldDeploy(appsToDeploy, app string) bool {
	return appsToDeploy == "all" || strings.Contains(appsToDeploy, app)
}

func deployRemotes(ctx context.Context, opts Options, appsToDeploy, storageAccount string) int {
	for _, remote := range webRemotes {
		if !shouldDeploy(appsToDeploy, remote) {
			continue
		}
		if rc := deployRemote(ctx, opts, remote, storageAccount); rc != 0 {
			return rc
		}
	}
	return 0
}

func deployRemote(ctx context.Context, opts Options, app, storageAccount string) int {
	if storageAccount == "" {
		if !isDevProfile(opts.Config) {
			opts.Log.Error("Cannot publish remote " + app + ": storage account is not configured.")
			return 1
		}
		opts.Log.Info("Skipping remote " + app + " upload: storage not set")
		return 0
	}
	opts.Log.Step("Building remote " + app + "...")
	result := opts.Az.Run(ctx, az.Cmd("pnpm", "exec", "nx", "build", app).
		WithDir(opts.Config.Root).WithEnv("CI=true"))
	if result.ExitCode != 0 {
		return result.ExitCode
	}
	opts.Log.Step("Uploading remote " + app + " to $web/remotes/" + app + "...")
	source := filepath.Join(opts.Config.Root, "dist", "apps", app, "browser")
	uploads := []struct {
		cacheControl string
		pattern      string
	}{
		{cacheControl: remoteFreshCacheControl},
		{cacheControl: remoteImmutableCache, pattern: remoteHashedJSPattern},
		{cacheControl: remoteImmutableCache, pattern: remoteHashedCSSPattern},
	}
	for _, upload := range uploads {
		if rc := opts.Az.Run(ctx, az.AZ(remoteUploadArgs(storageAccount, app, source, upload.cacheControl, upload.pattern)...)).ExitCode; rc != 0 {
			return rc
		}
	}
	return 0
}

func remoteUploadArgs(storageAccount, app, source, cacheControl, pattern string) []string {
	args := []string{
		"storage", "blob", "upload-batch",
		flagAccountName, storageAccount, flagAuthMode, "login",
		"--destination", "$web", "--destination-path", "remotes/" + app,
		"--source", source,
		"--content-cache-control", cacheControl,
		"--overwrite",
	}
	if pattern != "" {
		args = append(args, "--pattern", pattern)
	}
	return args
}

// resolveSWAName resolves the environment-scoped Static Web App and keeps a
// compatibility fallback to the legacy web-<base> name only for existing
// dev/prod deployments.
func resolveSWAName(ctx context.Context, opts Options) (string, error) {
	primary := opts.Config.SWAName()
	if staticWebAppExists(ctx, opts, primary) {
		return primary, nil
	}
	legacy := opts.Config.LegacySWAName()
	if legacy != primary && (isDevProfile(opts.Config) || isProdProfile(opts.Config)) && staticWebAppExists(ctx, opts, legacy) {
		opts.Log.Warn("Using legacy Static Web App name " + legacy + " for existing " + opts.Config.Environment + " deployment; migrate to " + primary + " with owner approval.")
		return legacy, nil
	}
	return "", fmt.Errorf("Static Web App %s not found in %s (legacy fallback only applies to existing dev/prod deployments)", primary, opts.Config.RGName)
}

func staticWebAppExists(ctx context.Context, opts Options, name string) bool {
	result := opts.Az.Capture(ctx, az.AZ(
		"staticwebapp", "show", flagName, name,
		flagResourceGroup, opts.Config.RGName, flagQuery, "name", "-o", "tsv",
	), false)
	return result.ExitCode == 0
}

func deployWebShell(ctx context.Context, opts Options, remotesBaseURL string, data *config.Outputs) int {
	swaName, err := resolveSWAName(ctx, opts)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	opts.Log.Step("Acquiring SWA token...")
	tokenResult := opts.Az.Capture(ctx, az.AZ(
		"staticwebapp", "secrets", "list", flagName, swaName,
		flagResourceGroup, opts.Config.RGName, flagQuery, "properties.apiKey", "-o", "tsv",
	), true)
	token := trim(tokenResult.Stdout)
	if token == "" {
		opts.Log.Error("Could not read Static Web App deployment token for " + swaName + ".")
		return 1
	}

	opts.Log.Step("Building web-shell...")
	result := opts.Az.Run(ctx, az.Cmd("pnpm", "exec", "nx", "build", webShellApp).
		WithDir(opts.Config.Root).WithEnv("CI=true"))
	if result.ExitCode != 0 {
		return result.ExitCode
	}

	shellDist := filepath.Join(opts.Config.Root, "dist", "apps", webShellApp, "browser")
	if err := prepareRemoteManifest(opts, shellDist, remotesBaseURL); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	deployDir, cleanup, err := prepareWebDeployment(opts, shellDist)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	defer cleanup()

	opts.Log.Step("Deploying web-shell to Azure Static Web Apps...")
	result = opts.Az.Run(ctx, az.Cmd(
		"npx", "-y", "@azure/static-web-apps-cli", "deploy", deployDir,
		"--deployment-token", token, "--env", "production",
	))
	if result.ExitCode != 0 {
		return result.ExitCode
	}
	bffAppName := data.GetString("bff.functionAppName")
	if bffAppName == "" && !isDevProfile(opts.Config) {
		opts.Log.Error("BFF function app name is required to link the Static Web App in " + opts.Config.Environment + ".")
		return 1
	}
	if bffAppName != "" {
		return linkBFF(ctx, opts, swaName, bffAppName)
	}
	return 0
}

func prepareRemoteManifest(opts Options, shellDist, remotesBaseURL string) error {
	templatePath := filepath.Join(shellDist, "federation.manifest.prod.json")
	manifestPath := filepath.Join(shellDist, "federation.manifest.json")
	templateExists := fileExists(templatePath)
	nonDev := !isDevProfile(opts.Config)
	if !templateExists {
		if nonDev {
			return fmt.Errorf("missing web shell federation manifest template %s", templatePath)
		}
		if remotesBaseURL != "" {
			return fmt.Errorf("missing web shell federation manifest template %s", templatePath)
		}
		return nil
	}
	if opts.Log.DryRun() {
		return nil
	}
	content, err := os.ReadFile(templatePath)
	if err != nil {
		return fmt.Errorf("read federation manifest template: %w", err)
	}
	rendered := string(content)
	if remotesBaseURL != "" {
		rendered = strings.ReplaceAll(rendered, "__REMOTES_BASE_URL__", remotesBaseURL)
	}
	if strings.Contains(rendered, "__REMOTES_BASE_URL__") {
		return fmt.Errorf("federation manifest still contains __REMOTES_BASE_URL__ placeholder")
	}
	if !json.Valid([]byte(rendered)) {
		return fmt.Errorf("rendered federation manifest is not valid JSON")
	}
	if err := os.WriteFile(manifestPath, []byte(rendered), 0o644); err != nil {
		return fmt.Errorf("write federation manifest: %w", err)
	}
	return nil
}

// prepareWebDeployment stages a disposable copy of the shell build for
// deployment. Dev overrides (noindex metadata/headers/robots) are written only
// to this temporary copy, so they can never leak back into build outputs or a
// later non-dev deployment.
func prepareWebDeployment(opts Options, shellDist string) (string, func(), error) {
	cleanupNoop := func() {
		// Dry-run mode returns the source directory without creating a staging copy to remove.
	}
	if opts.Log.DryRun() {
		return shellDist, cleanupNoop, nil
	}
	deployDir, err := os.MkdirTemp("", "memorywell-swa-deploy-*")
	if err != nil {
		return "", cleanupNoop, fmt.Errorf("create web deployment staging directory: %w", err)
	}
	cleanup := func() { _ = os.RemoveAll(deployDir) }
	if err := copyDirectory(shellDist, deployDir); err != nil {
		cleanup()
		return "", cleanupNoop, fmt.Errorf("stage web shell output: %w", err)
	}
	if isDevProfile(opts.Config) {
		if err := applyDevNoIndexPolicy(deployDir); err != nil {
			cleanup()
			return "", cleanupNoop, err
		}
	}
	return deployDir, cleanup, nil
}

func copyDirectory(source, target string) error {
	info, err := os.Stat(source)
	if err != nil {
		return fmt.Errorf("read web shell output %s: %w", source, err)
	}
	if !info.IsDir() {
		return fmt.Errorf("web shell output %s is not a directory", source)
	}
	return filepath.WalkDir(source, func(path string, entry os.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		rel, err := filepath.Rel(source, path)
		if err != nil {
			return err
		}
		if rel == "." {
			return nil
		}
		dest := filepath.Join(target, rel)
		if entry.IsDir() {
			return os.MkdirAll(dest, 0o755)
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		return os.WriteFile(dest, data, 0o644)
	})
}

func applyDevNoIndexPolicy(deployDir string) error {
	if err := os.WriteFile(filepath.Join(deployDir, "robots.txt"), []byte(devRobotsPolicy), 0o644); err != nil {
		return fmt.Errorf("write dev robots policy: %w", err)
	}
	if err := injectNoIndexMeta(filepath.Join(deployDir, "index.html")); err != nil {
		return err
	}
	return addNoIndexHeader(filepath.Join(deployDir, "staticwebapp.config.json"))
}

func injectNoIndexMeta(indexPath string) error {
	content, err := os.ReadFile(indexPath)
	if err != nil {
		return fmt.Errorf("read web shell index.html: %w", err)
	}
	html := string(content)
	lower := strings.ToLower(html)
	headEnd := strings.Index(lower, "</head>")
	if headEnd < 0 {
		return fmt.Errorf("web shell index.html is missing </head>")
	}
	updated := html[:headEnd] + "    " + devNoIndexMeta + "\n" + html[headEnd:]
	if err := os.WriteFile(indexPath, []byte(updated), 0o644); err != nil {
		return fmt.Errorf("write dev noindex meta tag: %w", err)
	}
	return nil
}

func addNoIndexHeader(configPath string) error {
	config := map[string]any{}
	content, err := os.ReadFile(configPath)
	if err == nil {
		if err := json.Unmarshal(content, &config); err != nil {
			return fmt.Errorf("parse web shell staticwebapp.config.json: %w", err)
		}
	} else if !os.IsNotExist(err) {
		return fmt.Errorf("read web shell staticwebapp.config.json: %w", err)
	}
	headers, _ := config["globalHeaders"].(map[string]any)
	if headers == nil {
		headers = map[string]any{}
	}
	headers["X-Robots-Tag"] = "noindex, nofollow"
	config["globalHeaders"] = headers
	rendered, err := json.MarshalIndent(config, "", "  ")
	if err != nil {
		return fmt.Errorf("encode web shell staticwebapp.config.json: %w", err)
	}
	if err := os.WriteFile(configPath, append(rendered, '\n'), 0o644); err != nil {
		return fmt.Errorf("write dev noindex header: %w", err)
	}
	return nil
}

func linkBFF(ctx context.Context, opts Options, swaName, bffAppName string) int {
	opts.Log.Step("Linking BFF as bring-your-own API...")
	bffOk := opts.Az.Capture(ctx, az.AZ(
		"functionapp", "show", flagName, bffAppName,
		flagResourceGroup, opts.Config.RGName, flagQuery, "name", "-o", "tsv",
	), false)
	if bffOk.ExitCode != 0 {
		opts.Log.Error("BFF Function App " + bffAppName + " not found in " + opts.Config.RGName + "; cannot link Static Web App.")
		return 1
	}
	subID := trim(opts.Az.Capture(ctx, az.AZ("account", "show", flagQuery, "id", "-o", "tsv"), true).Stdout)
	bffResourceID := "/subscriptions/" + subID + "/resourceGroups/" + opts.Config.RGName +
		"/providers/Microsoft.Web/sites/" + bffAppName
	region := trim(opts.Az.Capture(ctx, az.AZ(
		"staticwebapp", "show", flagName, swaName,
		flagResourceGroup, opts.Config.RGName, flagQuery, "location", "-o", "tsv",
	), true).Stdout)
	return opts.Az.Run(ctx, az.AZ(
		"staticwebapp", "backends", "link", flagName, swaName,
		flagResourceGroup, opts.Config.RGName,
		"--backend-resource-id", bffResourceID, "--backend-region", region,
	)).ExitCode
}

func ensureStorageAccess(ctx context.Context, opts Options, storageAccount string) {
	if !isDevProfile(opts.Config) || storageAccount == "" {
		return
	}
	result := opts.Az.Capture(ctx, az.AZ(
		"storage", "account", "show", flagName, storageAccount,
		flagResourceGroup, opts.Config.RGName, flagQuery, "id", "-o", "tsv",
	), false)
	if result.ExitCode != 0 {
		return
	}
	scope := trim(result.Stdout)
	if scope == "" {
		return
	}
	const role = "Storage Blob Data Contributor"
	if principal := os.Getenv("DEPLOYMENT_SP_OBJECT_ID"); principal != "" {
		opts.Az.Run(ctx, az.AZ(
			"role", "assignment", "create", "--role", role,
			"--assignee-object-id", principal, "--assignee-principal-type", "ServicePrincipal",
			"--scope", scope,
		))
	}
	user := opts.Az.Capture(ctx, az.AZ("ad", "signed-in-user", "show", flagQuery, "id", "-o", "tsv"), false)
	oid := trim(user.Stdout)
	if oid == "" {
		opts.Log.Warn("No signed-in user found; skipping the interactive storage grant.")
		return
	}
	opts.Az.Run(ctx, az.AZ(
		"role", "assignment", "create", "--role", role,
		"--assignee-object-id", oid, "--assignee-principal-type", "User",
		"--scope", scope,
	))
}

func storageDataAccessOK(ctx context.Context, opts Options, storageAccount string) bool {
	result := opts.Az.Capture(ctx, az.AZ(
		"storage", "container", "list", flagAccountName, storageAccount,
		flagAuthMode, "login", flagQuery, "length(@)", "-o", "tsv",
	), false)
	return result.ExitCode == 0
}

func waitForStorageAccess(ctx context.Context, opts Options, storageAccount string, timeout, interval time.Duration) bool {
	if !isDevProfile(opts.Config) || storageAccount == "" {
		return true
	}
	waited := time.Duration(0)
	for {
		if storageDataAccessOK(ctx, opts, storageAccount) {
			if waited > 0 {
				opts.Log.Success("Storage data access available after ~" + waited.String() + ".")
			}
			return true
		}
		if waited >= timeout {
			opts.Log.Warn("Storage data access not available after " + timeout.String() + "; uploads may fail.")
			return false
		}
		opts.Log.Warn("Waiting for storage role assignment to propagate (" + waited.String() + "/" + timeout.String() + ")...")
		opts.Sleep(interval)
		waited += interval
	}
}
