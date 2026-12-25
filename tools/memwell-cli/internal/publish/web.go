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
	"web-dashboard", "web-timeline", "web-capture", "web-chat",
	"web-review", "web-admin", "web-admin-invite-claim",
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
	start := opts.Now()
	opts.Log.InitCommandLog("publish-web")
	outputsPath, ok := resolveOutputsPath(opts)
	if !ok {
		if !opts.nested {
			reportPublishFailure(opts, "publish web", 1, nil, "resolve-outputs", start)
		}
		return 1
	}
	data, err := loadOutputs(opts, outputsPath)
	if err != nil {
		opts.Log.Error("Could not load provisioning outputs: " + err.Error())
		if !opts.nested {
			reportPublishFailure(opts, "publish web", 1, nil, "resolve-outputs", start)
		}
		return 1
	}
	storageAccount, remotesBaseURL, appsToDeploy := webSettings(data)

	rc := 0
	failedStep := ""
	completed := []string{}
	opts.Log.ProgressSteps(3, "Publishing web", func(p *log.Progress) {
		nonDev := !isDevProfile(opts.Config)
		if nonDev && storageAccount == "" {
			opts.Log.Error("MFE storage account is required for non-dev publishing; provision foundation or set MFE_STORAGE_ACCOUNT.")
			rc = 1
			failedStep = "prepare-web-target"
			p.Fail()
			return
		}
		if storageAccount != "" {
			ensureStorageAccess(ctx, opts, storageAccount)
			if nonDev {
				if !storageDataAccessOK(ctx, opts, storageAccount) {
					opts.Log.Error("No Entra ID data access to storage account " + storageAccount + "; grant the scoped deployment identity Storage Blob Data Contributor (interactive grants are disabled outside dev).")
					rc = 1
					failedStep = "prepare-web-target"
					p.Fail()
					return
				}
			} else if !waitForStorageAccess(ctx, opts, storageAccount, 300*time.Second, 15*time.Second) {
				opts.Log.Error("Storage data access unavailable for " + storageAccount + ".")
				rc = 1
				failedStep = "prepare-web-target"
				p.Fail()
				return
			}
		}
		remotesBaseURL = resolveRemotesBaseURL(ctx, opts, storageAccount, remotesBaseURL)
		if nonDev && remotesBaseURL == "" {
			opts.Log.Error("Remote manifest base URL could not be resolved for " + opts.Config.Environment + " publishing.")
			rc = 1
			failedStep = "prepare-web-target"
			p.Fail()
			return
		}
		p.Advance()
		completed = append(completed, "prepare-web-target")

		if shouldDeploy(appsToDeploy, webShellApp) {
			if rc = deployWebShell(ctx, opts, remotesBaseURL, data); rc != 0 {
				failedStep = "deploy-web-shell"
				p.Fail()
				return
			}
			p.Advance()
		} else {
			p.Skip("not selected")
		}
		completed = append(completed, "deploy-web-shell")

		if rc = deployRemotes(ctx, opts, appsToDeploy, storageAccount); rc != 0 {
			failedStep = "deploy-web-remotes"
			p.Fail()
			return
		}
		p.Advance()
		completed = append(completed, "deploy-web-remotes")
		opts.Log.Success("Published web micro-frontends")
	})
	if rc != 0 {
		if !opts.nested {
			reportPublishFailure(opts, "publish web", rc, completed, failedStep, start)
		}
		return rc
	}
	return 0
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
	return opts.Az.Run(ctx, az.AZ(
		"storage", "blob", "upload-batch",
		flagAccountName, storageAccount, flagAuthMode, "login",
		"--destination", "$web", "--destination-path", "remotes/"+app,
		"--source", filepath.Join(opts.Config.Root, "dist", "apps", app, "browser"),
		"--overwrite",
	)).ExitCode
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

	opts.Log.Step("Deploying web-shell to Azure Static Web Apps...")
	result = opts.Az.Run(ctx, az.Cmd(
		"npx", "-y", "@azure/static-web-apps-cli", "deploy", shellDist,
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
