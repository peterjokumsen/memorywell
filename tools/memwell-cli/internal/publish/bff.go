package publish

import (
	"context"
	"fmt"
	"os"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	publishBFFCommand  = "publish-bff"
	preparePublishStep = "prepare-publish"
)

// PublishBFF deploys the Python BFF artifact with Azure remote build.
func PublishBFF(ctx context.Context, opts Options) int {
	opts.setDefaults()
	start := opts.Now()
	opts.Log.InitCommandLog(publishBFFCommand)
	fingerprint := pythonArtifactFingerprint(opts.Config.Root, "bff")
	if opts.shouldSkip("publish:bff", fingerprint) {
		opts.Log.ProgressSteps(1, "Publishing BFF", func(p *log.Progress) {
			p.Skip("cache-hit")
		})
		opts.Log.Success("Skipping publish-bff: code unchanged [cache-hit].")
		return 0
	}
	rc, failedStep, completed := runBFFPublish(ctx, opts, fingerprint)
	if rc != 0 {
		if !opts.nested {
			reportPublishFailure(opts, "publish bff", rc, completed, failedStep, start)
		}
		return rc
	}
	return 0
}

func runBFFPublish(ctx context.Context, opts Options, fingerprint string) (int, string, []string) {
	rc := 0
	failedStep := ""
	completed := []string{}
	opts.Log.ProgressSteps(2, "Publishing BFF", func(p *log.Progress) {
		bffAppName, ok := resolveBFFPublishTarget(opts)
		if !ok {
			failedStep = preparePublishStep
			p.Fail()
			rc = 1
			return
		}
		artifact, err := preparePythonArtifact(opts, "bff")
		if err != nil {
			opts.Log.Error("Could not package Python BFF artifact: " + err.Error())
			failedStep = preparePublishStep
			p.Fail()
			rc = 1
			return
		}
		if opts.Log.DryRun() {
			opts.Log.Info("  (dry-run) package Python BFF artifact for " + bffAppName)
		} else {
			opts.Log.Info("  " + stagedArtifactSummary(artifact))
		}
		p.Advance()
		completed = append(completed, preparePublishStep)

		code, err := publishBFFCode(ctx, opts, bffAppName, artifact)
		rc = code
		if err != nil {
			failedStep = publishBFFCommand
			p.Fail()
			return
		}
		p.Advance()
		completed = append(completed, publishBFFCommand)
		opts.Log.Success("Published Python BFF")
		opts.recordSuccess("publish:bff", fingerprint)
	})
	return rc, failedStep, completed
}

func resolveBFFPublishTarget(opts Options) (string, bool) {
	outputsPath, ok := resolveOutputsPath(opts)
	if !ok {
		return "", false
	}
	outputs, err := loadOutputs(opts, outputsPath)
	if err != nil {
		opts.Log.Error("Could not load provisioning outputs: " + err.Error())
		return "", false
	}
	bffAppName := outputs.GetString("bff.functionAppName")
	if bffAppName == "" {
		bffAppName = os.Getenv("BFF_FUNCTION_APP_NAME")
	}
	if bffAppName == "" && opts.Log.DryRun() {
		bffAppName = "bff-" + opts.Config.BaseName + "-" + opts.Config.Environment
	}
	if bffAppName == "" {
		opts.Log.Error("BFF function app name must be provided via outputs or BFF_FUNCTION_APP_NAME")
		return "", false
	}
	if !opts.LookPath("func") {
		opts.Log.Error("Azure Functions Core Tools (func) not found.")
		return "", false
	}
	return bffAppName, true
}

func publishBFFCode(ctx context.Context, opts Options, bffAppName string, artifact pythonArtifact) (int, error) {
	rc := 0
	err := opts.Log.Action("Publishing Python BFF to "+bffAppName+"...", func() error {
		rc = opts.Az.Run(ctx, az.Cmd(
			"func", "azure", "functionapp", "publish", bffAppName, "--build", "remote",
		).WithDir(artifact.StagingDir)).ExitCode
		if rc != 0 {
			return fmt.Errorf("exit %d", rc)
		}
		return nil
	})
	return rc, err
}
