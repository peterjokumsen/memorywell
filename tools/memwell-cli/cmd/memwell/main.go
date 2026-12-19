// Command memwell is the Go replacement for the MemoryWell automation scripts.
package main

import (
	"context"
	"os"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cli"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// version is overridden at build time with -ldflags "-X main.version=...".
var version = "dev"

func main() {
	os.Exit(run(os.Args[1:]))
}

func run(args []string) int {
	cfg, err := config.Load()
	if err != nil {
		os.Stderr.WriteString("error: " + err.Error() + "\n")
		return 1
	}

	logger := log.NewFromEnv(cfg.Root, os.Stderr, os.Stdout)
	dryRun := hasFlag(args, "--dry-run")
	logger.SetDryRun(dryRun)

	rc := &cli.RunContext{
		Config:  cfg,
		Logger:  logger,
		Az:      cli.NewAzureRunner(logger),
		Stdout:  os.Stdout,
		Stderr:  os.Stderr,
		Stdin:   os.Stdin,
		DryRun:  dryRun,
		Yes:     hasFlag(args, "-y", "--yes", "--non-interactive", "--ci"),
		Version: version,
	}
	return cli.Run(context.Background(), rc, args)
}

func hasFlag(args []string, names ...string) bool {
	for _, arg := range args {
		for _, name := range names {
			if arg == name {
				return true
			}
		}
	}
	return false
}
