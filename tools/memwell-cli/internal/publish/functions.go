package publish

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	checkPrerequisitesStep  = "check-prerequisites"
	publishFunctionCodeStep = "publish-function-code"
)

// PublishFunctions deploys the .NET isolated Functions app.
func PublishFunctions(ctx context.Context, opts Options) int {
	opts.setDefaults()
	start := opts.Now()
	opts.Log.InitCommandLog("publish-functions")
	fingerprint := cache.DirFingerprint(filepath.Join(opts.Config.Root, "backends", "workers"))
	if opts.shouldSkip("publish:functions", fingerprint) {
		opts.Log.ProgressSteps(1, "Publishing functions", func(p *log.Progress) {
			p.Skip("cache-hit")
		})
		opts.Log.Success("Skipping publish-functions: code unchanged [cache-hit].")
		return 0
	}
	ensureDotnetRuntime(opts, filepath.Join(opts.Config.Root, "backends", "workers"))

	rc := 0
	failedStep := ""
	completed := []string{}
	opts.Log.ProgressSteps(3, "Publishing functions", func(p *log.Progress) {
		if !opts.LookPath("func") {
			opts.Log.Error("Azure Functions Core Tools (func) not found.")
			opts.Log.Error("Install it with: npm install -g azure-functions-core-tools@4 --unsafe-perm")
			failedStep = checkPrerequisitesStep
			p.Fail()
			rc = 1
			return
		}
		opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))
		if rc = checkFunctionsPrerequisites(ctx, opts); rc != 0 {
			failedStep = checkPrerequisitesStep
			p.Fail()
			return
		}
		p.Advance()
		completed = append(completed, checkPrerequisitesStep)

		csproj := filepath.Join(opts.Config.Root, "backends", "workers", "MemoryWell.Workers.csproj")
		if !fileExists(csproj) {
			opts.Log.Error("Missing " + csproj)
			failedStep = publishFunctionCodeStep
			p.Fail()
			rc = 1
			return
		}
		if rc = publishFunctionCode(ctx, opts); rc != 0 {
			failedStep = publishFunctionCodeStep
			p.Fail()
			return
		}
		p.Advance()
		completed = append(completed, publishFunctionCodeStep)

		updateFunctionHost(ctx, opts)
		p.Advance()
		completed = append(completed, "update-function-host")
		opts.Log.Success("Function App code published: " + opts.Config.FunctionAppName)
		opts.recordSuccess("publish:functions", fingerprint)
	})
	if rc != 0 {
		if !opts.nested {
			reportPublishFailure(opts, "publish functions", rc, completed, failedStep, start)
		}
		return rc
	}
	return 0
}

func checkFunctionsPrerequisites(ctx context.Context, opts Options) int {
	rc := 0
	_ = opts.Log.Action("Checking "+opts.Config.FunctionAppName+" prerequisites...", func() error {
		if rc = checkFunctionsGroup(ctx, opts); rc == 0 {
			rc = checkFunctionApp(ctx, opts)
		}
		return nil
	})
	return rc
}

func checkFunctionsGroup(ctx context.Context, opts Options) int {
	opts.Log.Debug("Checking resource group " + opts.Config.RGName + "...")
	group := opts.Az.Capture(ctx, az.AZ(
		"group", "show", flagName, opts.Config.RGName,
		flagQuery, "properties.provisioningState", "-o", "tsv",
	), true)
	if group.ExitCode != 0 {
		opts.Log.Error("Resource group " + opts.Config.RGName + " does not exist. Run provision first.")
		return 1
	}
	if trim(group.Stdout) == "Deleting" {
		opts.Log.Error("Resource group is still deleting.")
		return 1
	}
	return 0
}

func checkFunctionApp(ctx context.Context, opts Options) int {
	opts.Log.Debug("Checking Function App " + opts.Config.FunctionAppName + "...")
	app := opts.Az.Capture(ctx, az.AZ(
		"functionapp", "show", flagName, opts.Config.FunctionAppName, "--resource-group", opts.Config.RGName,
		flagQuery, "properties.state", "-o", "tsv",
	), true)
	state := trim(app.Stdout)
	if app.ExitCode != 0 || state == "" {
		opts.Log.Error("Function App " + opts.Config.FunctionAppName + " not found in " + opts.Config.RGName + ".")
		opts.Log.Error("Deploy the infrastructure first: ./tools/shims/memwell provision env --bicep-only")
		return 1
	}
	opts.Log.Success("Function App state: " + state)
	return 0
}

func publishFunctionCode(ctx context.Context, opts Options) int {
	rc := 0
	_ = opts.Log.Action("Publishing .NET isolated Functions to "+opts.Config.FunctionAppName+"...", func() error {
		rc = opts.Az.Run(ctx, az.Cmd(
			"func", "azure", "functionapp", "publish", opts.Config.FunctionAppName, "--dotnet-version", "10.0",
		).WithDir(filepath.Join(opts.Config.Root, "backends", "workers"))).ExitCode
		return nil
	})
	return rc
}

func updateFunctionHost(ctx context.Context, opts Options) {
	opts.Log.Step("Reading the deployed hostname...")
	host := opts.Az.Capture(ctx, az.AZ(
		"functionapp", "show", flagName, opts.Config.FunctionAppName, "--resource-group", opts.Config.RGName,
		flagQuery, "properties.defaultHostName", "-o", "tsv",
	), true)
	hostname := trim(host.Stdout)
	if hostname == "" {
		opts.Log.Warn("Could not read defaultHostName for " + opts.Config.FunctionAppName + ".")
		return
	}
	opts.Log.LogVars(
		"FunctionApp="+opts.Config.FunctionAppName,
		"Hostname="+hostname,
	)
	updateFunctionsBruno(opts, hostname)
}

func updateFunctionsBruno(opts Options, hostname string) {
	brunoDevEnv := filepath.Join(opts.Config.Root, "bruno", "environments", "dev.yml")
	switch {
	case opts.Log.DryRun():
		opts.Log.Info("  (dry-run) Bruno fns_url -> https://" + hostname)
	case fileExists(brunoDevEnv):
		if brunoSetVar(brunoDevEnv, "fns_url", "https://"+hostname) {
			opts.Log.Success("  Bruno fns_url -> https://" + hostname)
		} else {
			opts.Log.Warn("  Bruno variable 'fns_url' not found")
		}
	default:
		opts.Log.Warn("  Bruno dev environment not found")
	}
}

func ensureDotnetRuntime(opts Options, projectDir string) {
	if opts.Log.DryRun() {
		return
	}
	settingsPath := filepath.Join(projectDir, "local.settings.json")
	data := map[string]any{}
	if raw, err := os.ReadFile(settingsPath); err == nil {
		if err := json.Unmarshal(raw, &data); err != nil {
			opts.Log.Warn("Could not parse " + settingsPath + ": " + err.Error())
			return
		}
	}
	if _, ok := data["IsEncrypted"]; !ok {
		data["IsEncrypted"] = false
	}
	values, ok := data["Values"].(map[string]any)
	if !ok {
		values = map[string]any{}
		data["Values"] = values
	}
	values["FUNCTIONS_WORKER_RUNTIME"] = "dotnet-isolated"
	encoded, err := json.MarshalIndent(data, "", "  ")
	if err != nil {
		return
	}
	if err := os.WriteFile(settingsPath, append(encoded, '\n'), 0o600); err != nil {
		opts.Log.Warn("Could not update " + settingsPath + ": " + err.Error())
	}
}
