package publish

import (
	"context"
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
	data := loadOutputs(opts, outputsPath)
	storageAccount, remotesBaseURL, appsToDeploy := webSettings(data)

	rc := 0
	failedStep := ""
	completed := []string{}
	opts.Log.ProgressSteps(3, "Publishing web", func(p *log.Progress) {
		ensureStorageAccess(ctx, opts, storageAccount)
		waitForStorageAccess(ctx, opts, storageAccount, 300*time.Second, 15*time.Second)
		remotesBaseURL = resolveRemotesBaseURL(ctx, opts, storageAccount, remotesBaseURL)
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

func deployWebShell(ctx context.Context, opts Options, remotesBaseURL string, data *config.Outputs) int {
	opts.Log.Step("Acquiring SWA token...")
	token := trim(opts.Az.Capture(ctx, az.AZ(
		"staticwebapp", "secrets", "list", flagName, "web-"+opts.Config.BaseName,
		flagResourceGroup, opts.Config.RGName, flagQuery, "properties.apiKey", "-o", "tsv",
	), true).Stdout)

	opts.Log.Step("Building web-shell...")
	result := opts.Az.Run(ctx, az.Cmd("pnpm", "exec", "nx", "build", webShellApp).
		WithDir(opts.Config.Root).WithEnv("CI=true"))
	if result.ExitCode != 0 {
		return result.ExitCode
	}

	shellDist := filepath.Join(opts.Config.Root, "dist", "apps", webShellApp, "browser")
	manifest := filepath.Join(shellDist, "federation.manifest.prod.json")
	if !opts.Log.DryRun() && remotesBaseURL != "" && fileExists(manifest) {
		if content, err := os.ReadFile(manifest); err == nil {
			replaced := strings.ReplaceAll(string(content), "__REMOTES_BASE_URL__", remotesBaseURL)
			if err := os.WriteFile(filepath.Join(shellDist, "federation.manifest.json"), []byte(replaced), 0o644); err != nil {
				opts.Log.Warn("Could not write federation manifest: " + err.Error())
			}
		}
	}

	opts.Log.Step("Deploying web-shell to Azure Static Web Apps...")
	result = opts.Az.Run(ctx, az.Cmd(
		"npx", "-y", "@azure/static-web-apps-cli", "deploy", shellDist,
		"--deployment-token", token, "--env", "production",
	))
	if result.ExitCode != 0 {
		return result.ExitCode
	}
	if bffAppName := data.GetString("bff.functionAppName"); bffAppName != "" {
		return linkBFF(ctx, opts, bffAppName)
	}
	return 0
}

func linkBFF(ctx context.Context, opts Options, bffAppName string) int {
	opts.Log.Step("Linking BFF as bring-your-own API...")
	subID := trim(opts.Az.Capture(ctx, az.AZ("account", "show", flagQuery, "id", "-o", "tsv"), true).Stdout)
	bffResourceID := "/subscriptions/" + subID + "/resourceGroups/" + opts.Config.RGName +
		"/providers/Microsoft.Web/sites/" + bffAppName
	region := trim(opts.Az.Capture(ctx, az.AZ(
		"staticwebapp", "show", flagName, "web-"+opts.Config.BaseName,
		flagResourceGroup, opts.Config.RGName, flagQuery, "location", "-o", "tsv",
	), true).Stdout)
	return opts.Az.Run(ctx, az.AZ(
		"staticwebapp", "backends", "link", flagName, "web-"+opts.Config.BaseName,
		flagResourceGroup, opts.Config.RGName,
		"--backend-resource-id", bffResourceID, "--backend-region", region,
	)).ExitCode
}

func ensureStorageAccess(ctx context.Context, opts Options, storageAccount string) {
	if opts.Config.Environment != "dev" || storageAccount == "" {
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
	if opts.Config.Environment != "dev" || storageAccount == "" {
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
