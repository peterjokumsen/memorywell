package publish

import (
	"context"
	"os"
	"path/filepath"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
)

// PublishBFF deploys the .NET isolated BFF.
func PublishBFF(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("publish-bff")
	fingerprint := cache.DirFingerprint(filepath.Join(opts.Config.Root, "bffs", "web-bff"))
	if opts.shouldSkip("publish:bff", fingerprint) {
		opts.Log.Success("Skipping publish-bff: code unchanged [cache-hit].")
		return 0
	}
	ensureDotnetRuntime(opts, filepath.Join(opts.Config.Root, "bffs", "web-bff"))

	outputsPath, ok := resolveOutputsPath(opts)
	if !ok {
		return 1
	}
	bffAppName := loadOutputs(opts, outputsPath).GetString("bff.functionAppName")
	if bffAppName == "" {
		bffAppName = os.Getenv("BFF_FUNCTION_APP_NAME")
	}
	if bffAppName == "" {
		opts.Log.Error("BFF function app name must be provided via outputs or BFF_FUNCTION_APP_NAME")
		return 1
	}
	if !opts.LookPath("func") {
		opts.Log.Error("Azure Functions Core Tools (func) not found.")
		return 1
	}

	rc := 0
	_ = opts.Log.Action("Publishing .NET isolated BFF to "+bffAppName+"...", func() error {
		rc = opts.Az.Run(ctx, az.Cmd(
			"func", "azure", "functionapp", "publish", bffAppName, "--dotnet-version", "10.0",
		).WithDir(filepath.Join(opts.Config.Root, "bffs", "web-bff"))).ExitCode
		return nil
	})
	if rc != 0 {
		return rc
	}
	opts.Log.Success("Published .NET isolated BFF")
	opts.recordSuccess("publish:bff", fingerprint)
	return 0
}
