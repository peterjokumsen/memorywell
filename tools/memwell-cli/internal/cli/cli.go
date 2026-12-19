// Package cli dispatches memwell subcommands.
package cli

import (
	"context"
	"fmt"
	"io"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// RunContext is the explicitly constructed dependency set for one invocation.
type RunContext struct {
	Config  config.Config
	Logger  *log.Logger
	Az      az.Runner
	Stdout  io.Writer
	Stderr  io.Writer
	Stdin   io.Reader
	DryRun  bool
	Yes     bool
	Version string
}

// NewAzureRunner builds the production az Runner.
func NewAzureRunner(logger *log.Logger) az.Runner { return az.NewCLI(logger) }

// Run dispatches args and returns the process exit code.
func Run(ctx context.Context, rc *RunContext, args []string) int {
	rest := args
	for len(rest) > 0 && strings.HasPrefix(rest[0], "-") {
		switch rest[0] {
		case "--dry-run", "-y", "--yes", "--non-interactive", "--ci", "--verbose":
			rest = rest[1:]
		case "-h", "--help":
			usage(rc.Stdout)
			return 0
		case "--version":
			fmt.Fprintln(rc.Stdout, rc.Version)
			return 0
		default:
			rc.Logger.Error("Unknown option: " + rest[0])
			usage(rc.Stderr)
			return 2
		}
	}
	if len(rest) == 0 {
		usage(rc.Stdout)
		return 0
	}
	command, rest := rest[0], rest[1:]
	switch command {
	case "help":
		usage(rc.Stdout)
		return 0
	case "version":
		fmt.Fprintln(rc.Stdout, rc.Version)
		return 0
	case "check":
		return checkCommand(ctx, rc, rest)
	default:
		rc.Logger.Error("Unknown command: " + command)
		usage(rc.Stderr)
		return 2
	}
}

func checkCommand(_ context.Context, rc *RunContext, args []string) int {
	target := "state"
	if len(args) > 0 && (args[0] == "state" || args[0] == "logging") {
		target, args = args[0], args[1:]
	}
	if target == "logging" {
		return checkLogging(rc)
	}
	rc.Logger.Error("check state is not part of this migration slice yet.")
	rc.Logger.Info("Use ./scripts/check state until the Go command lands.")
	return 64
}

func checkLogging(rc *RunContext) int {
	rc.Logger.Step("check-logging: validating logging backends")
	rc.Logger.Info("info line")
	rc.Logger.Success("success line")
	rc.Logger.Warn("warn line")
	rc.Logger.Error("error line")
	rc.Logger.Debug("debug line")
	rc.Logger.Success("Logging self-check passed.")
	return 0
}

func usage(w io.Writer) {
	fmt.Fprint(w, `memwell - MemoryWell automation CLI

Usage:
  memwell <command> [options]

Commands:
  check logging   Validate the logging backends
  check state     Report Azure resource provisioning state (not migrated yet)
  version         Print the version
  help            Show this help
`)
}
