// Command memwell is the Go replacement for the MemoryWell automation scripts.
package main

import (
	"context"
	"fmt"
	"io"
	"os"
	"os/signal"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cli"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// version is overridden at build time with -ldflags "-X main.version=...".
var version = "dev"

func main() {
	os.Exit(run(os.Args[1:], os.Stdout, os.Stderr, os.Stdin))
}

func run(args []string, stdout, stderr io.Writer, stdin io.Reader) int {
	cfg, err := config.Load()
	if err != nil {
		fmt.Fprintln(stderr, "error: "+err.Error())
		return 1
	}
	if cfg.BaseName != "" {
		if err := cfg.ExportDerivedEnv(); err != nil {
			fmt.Fprintln(stderr, "error: "+err.Error())
			return 1
		}
	}

	logger := log.NewFromEnv(cfg.Root, stderr, stdout)
	logger.SetVerbose(hasFlag(args, "--verbose"))
	dryRun := hasFlag(args, "--dry-run")
	logger.SetDryRun(dryRun)

	rc := &cli.RunContext{
		Config:  cfg,
		Logger:  logger,
		Az:      cli.NewAzureRunner(logger),
		Stdout:  stdout,
		Stderr:  stderr,
		Stdin:   stdin,
		DryRun:  dryRun,
		Yes:     hasFlag(args, "-y", "--yes", "--non-interactive", "--ci"),
		Version: version,
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	return cli.Run(ctx, rc, args)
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
