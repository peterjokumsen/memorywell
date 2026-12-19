// Package cli dispatches memwell subcommands.
package cli

import (
	"context"
	"flag"
	"fmt"
	"io"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/check"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/clearcache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cost"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/generateenv"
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
	case "cost":
		return costCommand(ctx, rc, rest)
	case "clear-cache":
		return clearCacheCommand(rc, rest)
	case "generate-env":
		return generateEnvCommand(ctx, rc, rest)
	default:
		rc.Logger.Error("Unknown command: " + command)
		usage(rc.Stderr)
		return 2
	}
}

func checkCommand(ctx context.Context, rc *RunContext, args []string) int {
	return check.Run(ctx, check.Options{
		Config: rc.Config,
		Log:    rc.Logger,
		Az:     rc.Az,
		Sub:    deploy.New(rc.Az, rc.Logger),
	}, args)
}

func costCommand(ctx context.Context, rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("cost", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	days := fs.Int("days", 30, "number of days to query")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	return cost.Run(ctx, cost.Options{Config: rc.Config, Log: rc.Logger, Az: rc.Az, Days: *days})
}

func clearCacheCommand(rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("clear-cache", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	if err := fs.Parse(args); err != nil {
		return 2
	}
	target := "all"
	if fs.NArg() > 0 {
		target = fs.Arg(0)
	}
	return clearcache.Run(clearcache.Options{Config: rc.Config, Out: rc.Stdout, Err: rc.Stderr}, target)
}

func generateEnvCommand(ctx context.Context, rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("generate-env", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	baseName := fs.String("base-name", "", "base resource name")
	environment := fs.String("environment", "", "dev, test or prod")
	location := fs.String("location", "", "Azure region")
	force := fs.Bool("force", false, "replace an existing .env")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	return generateenv.Run(ctx, generateenv.Options{
		Config: rc.Config,
		Log:    rc.Logger,
		Az:     rc.Az,
	}, generateenv.Params{
		BaseName:    *baseName,
		Environment: *environment,
		Location:    *location,
		Force:       *force,
	})
}

func usage(w io.Writer) {
	fmt.Fprint(w, `memwell - MemoryWell automation CLI

Usage:
  memwell <command> [options]

Commands:
  check logging   Validate the logging backends
  check state     Report Azure resource provisioning state
  cost            Report month-to-date Azure cost (--days N)
  clear-cache     Remove provision/publish caches (all|provision|publish)
  generate-env    Generate .env from .env.example
  version         Print the version
  help            Show this help
`)
}
