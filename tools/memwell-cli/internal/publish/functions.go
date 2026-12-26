package publish

import (
	"context"
	"path/filepath"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	checkPrerequisitesStep  = "check-prerequisites"
	publishFunctionCodeStep = "publish-function-code"
)

// PublishFunctions deploys the Python Workers artifact with Azure remote build.
func PublishFunctions(ctx context.Context, opts Options) int {
	opts.setDefaults()
	start := opts.Now()
	opts.Log.InitCommandLog("publish-functions")
	fingerprint := pythonArtifactFingerprint(opts.Config.Root, "workers")
	if opts.shouldSkip("publish:functions", fingerprint) {
		opts.Log.ProgressSteps(1, "Publishing functions", func(p *log.Progress) {
			p.Skip("cache-hit")
		})
		opts.Log.Success("Skipping publish-functions: code unchanged [cache-hit].")
		return 0
	}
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

		artifact, err := preparePythonArtifact(opts, "workers")
		if err != nil {
			opts.Log.Error("Could not package Python Functions artifact: " + err.Error())
			failedStep = publishFunctionCodeStep
			p.Fail()
			rc = 1
			return
		}
		if opts.Log.DryRun() {
			opts.Log.Info("  (dry-run) package Python Functions artifact for " + opts.Config.FunctionAppName)
		} else {
			opts.Log.Info("  " + stagedArtifactSummary(artifact))
		}
		if rc = publishFunctionCode(ctx, opts, artifact); rc != 0 {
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

func publishFunctionCode(ctx context.Context, opts Options, artifact pythonArtifact) int {
	rc := 0
	_ = opts.Log.Action("Publishing Python Functions to "+opts.Config.FunctionAppName+"...", func() error {
		rc = opts.Az.Run(ctx, az.Cmd(
			"func", "azure", "functionapp", "publish", opts.Config.FunctionAppName, "--build", "remote",
		).WithDir(artifact.StagingDir)).ExitCode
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
