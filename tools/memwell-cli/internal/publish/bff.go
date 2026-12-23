package publish

import (
	"context"
	"fmt"
	"os"
	"path/filepath"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// PublishBFF deploys the .NET isolated BFF.
func PublishBFF(ctx context.Context, opts Options) int {
	opts.setDefaults()
	start := opts.Now()
	opts.Log.InitCommandLog("publish-bff")
	fingerprint := cache.DirFingerprint(filepath.Join(opts.Config.Root, "backends", "bff"))
	if opts.shouldSkip("publish:bff", fingerprint) {
		opts.Log.ProgressSteps(1, "Publishing BFF", func(p *log.Progress) {
			p.Skip("cache-hit")
		})
		opts.Log.Success("Skipping publish-bff: code unchanged [cache-hit].")
		return 0
	}
	ensureDotnetRuntime(opts, filepath.Join(opts.Config.Root, "backends", "bff"))

	rc := 0
	failedStep := ""
	completed := []string{}
	opts.Log.ProgressSteps(2, "Publishing BFF", func(p *log.Progress) {
		outputsPath, ok := resolveOutputsPath(opts)
		if !ok {
			failedStep = "prepare-publish"
			p.Fail()
			rc = 1
			return
		}
		bffAppName := loadOutputs(opts, outputsPath).GetString("bff.functionAppName")
		if bffAppName == "" {
			bffAppName = os.Getenv("BFF_FUNCTION_APP_NAME")
		}
		if bffAppName == "" && opts.Log.DryRun() {
			bffAppName = "bff-" + opts.Config.BaseName + "-" + opts.Config.Environment
		}
		if bffAppName == "" {
			opts.Log.Error("BFF function app name must be provided via outputs or BFF_FUNCTION_APP_NAME")
			failedStep = "prepare-publish"
			p.Fail()
			rc = 1
			return
		}
		if !opts.LookPath("func") {
			opts.Log.Error("Azure Functions Core Tools (func) not found.")
			failedStep = "prepare-publish"
			p.Fail()
			rc = 1
			return
		}
		p.Advance()
		completed = append(completed, "prepare-publish")

		err := opts.Log.Action("Publishing .NET isolated BFF to "+bffAppName+"...", func() error {
			rc = opts.Az.Run(ctx, az.Cmd(
				"func", "azure", "functionapp", "publish", bffAppName, "--dotnet-version", "10.0",
			).WithDir(filepath.Join(opts.Config.Root, "backends", "bff"))).ExitCode
			if rc != 0 {
				return fmt.Errorf("exit %d", rc)
			}
			return nil
		})
		if err != nil {
			failedStep = "publish-bff"
			p.Fail()
			return
		}
		p.Advance()
		completed = append(completed, "publish-bff")
		opts.Log.Success("Published .NET isolated BFF")
		opts.recordSuccess("publish:bff", fingerprint)
	})
	if rc != 0 {
		if !opts.nested {
			reportPublishFailure(opts, "publish bff", rc, completed, failedStep, start)
		}
		return rc
	}
	return 0
}
