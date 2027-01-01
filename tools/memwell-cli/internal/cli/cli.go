// Package cli dispatches memwell subcommands.
package cli

import (
	"bufio"
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/backup"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/check"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/clearcache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cost"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/coverage"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/generateenv"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/identity"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/owner"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/provision"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/publish"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/screenshotreport"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/seed"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/teardown"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/validate"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/verifyseed"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/visualdiff"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/workspace_release"
)

const (
	dryRunFlag            = "dry-run"
	nonInteractiveFlag    = "non-interactive"
	commandClearCache     = "clear-cache"
	ignoreCacheUsage      = "ignore cached provision results"
	skipConfirmationUsage = "skip destructive-change confirmations"
	teardownYesUsage      = "confirm destructive teardown non-interactively"
)

// RunContext is the explicitly constructed dependency set for one invocation.
type RunContext struct {
	Config        config.Config
	Logger        *log.Logger
	Az            az.Runner
	ReleaseRunner workspace_release.Runner
	Stdout        io.Writer
	Stderr        io.Writer
	Stdin         io.Reader
	DryRun        bool
	Yes           bool
	Version       string
	// LookPath checks executable availability; nil defaults to az.Which.
	LookPath func(string) bool
}

// NewAzureRunner builds the production az Runner.
func NewAzureRunner(logger *log.Logger) az.Runner { return az.NewCLI(logger) }

func lookPath(rc *RunContext) func(string) bool {
	if rc.LookPath != nil {
		return rc.LookPath
	}
	return az.Which
}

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
	case "backup":
		return backupCommand(ctx, rc, rest)
	case "cost":
		return costCommand(ctx, rc, rest)
	case commandClearCache:
		return clearCacheCommand(rc, rest)
	case "generate-env":
		return generateEnvCommand(ctx, rc, rest)
	case "validate":
		return validateCommand(ctx, rc, rest)
	case "teardown":
		return teardownCommand(ctx, rc, rest)
	case "publish":
		return publishCommand(ctx, rc, rest)
	case "workspace-release":
		return workspaceReleaseCommand(ctx, rc, rest)
	case "provision":
		return provisionCommand(ctx, rc, rest)
	case "identity":
		return identityCommand(ctx, rc, rest)
	case "seed":
		return seedCommand(ctx, rc)
	case "owner":
		return ownerCommand(ctx, rc, rest)
	case "verify-seed":
		return verifySeedCommand(ctx, rc)
	case "summarize-coverage":
		return coverageCommand(rc, rest)
	case "visual-diff":
		return visualDiffCommand(rc, rest)
	case "screenshot-report":
		return screenshotReportCommand(rc, rest)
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

func validateCommand(ctx context.Context, rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("validate", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	outDir := fs.String("outdir", "build/bicep", "compiled output directory")
	skipParams := fs.Bool("skip-params", false, "skip .bicepparam files")
	projectRoot := fs.String("root", "", "workspace-relative Bicep project root (default infra)")
	files := fs.String("files", "", "comma-separated workspace-relative Bicep files")
	operation := fs.String("operation", "build", "build, lint, format-check or format")
	positional, code := parseInterspersed(fs, args)
	if code >= 0 {
		return code
	}
	target := "bicep"
	if len(positional) > 0 {
		target = positional[0]
	}
	checkOpts := check.Options{
		Config: rc.Config,
		Log:    rc.Logger,
		Az:     rc.Az,
		Sub:    deploy.New(rc.Az, rc.Logger),
	}
	opts := validate.Options{
		Config:      rc.Config,
		Log:         rc.Logger,
		Az:          rc.Az,
		OutDir:      *outDir,
		SkipParams:  *skipParams,
		Checker:     groupChecker{opts: checkOpts},
		LookPath:    lookPath(rc),
		ProjectRoot: *projectRoot,
		Files:       splitList(*files),
		Operation:   *operation,
	}
	switch target {
	case "bicep":
		return validate.RunBicep(ctx, opts)
	case "resources":
		return validate.RunResources(ctx, opts)
	case "telemetry":
		return validate.RunTelemetry(ctx, opts)
	default:
		rc.Logger.Error("Unknown validate target: " + target)
		return 2
	}
}

type groupChecker struct{ opts check.Options }

func splitList(value string) []string {
	if strings.TrimSpace(value) == "" {
		return nil
	}
	parts := strings.Split(value, ",")
	values := make([]string, 0, len(parts))
	for _, part := range parts {
		if trimmed := strings.TrimSpace(part); trimmed != "" {
			values = append(values, trimmed)
		}
	}
	return values
}

func (g groupChecker) CheckGroup(ctx context.Context, rg string, summary bool) int {
	return check.RunSingleGroup(ctx, g.opts, rg, summary)
}

func teardownCommand(ctx context.Context, rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("teardown", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	purgeVault := fs.Bool("purge-vault", false, "purge the soft-deleted Key Vault")
	shared := fs.Bool("shared", false, "also delete the shared resource group (implies --allow-shared-delete)")
	allowShared := fs.Bool("allow-shared-delete", false, "explicitly authorize deleting the shared resource group (implied by --shared)")
	dryRun := fs.Bool(dryRunFlag, false, "inventory and validate without deleting anything")
	yes := fs.Bool("yes", false, teardownYesUsage)
	fs.BoolVar(yes, "y", false, teardownYesUsage)
	fs.BoolVar(yes, nonInteractiveFlag, false, teardownYesUsage)
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	dryRunRequested := *dryRun || rc.DryRun
	// Teardown dry-run is a read-only Azure inventory, not a mocked-command
	// simulation, so clear any logger-level dry-run set for global flags.
	if rc.Logger.DryRun() {
		rc.Logger.SetDryRun(false)
	}
	if *yes {
		rc.Yes = true
	}
	if err := rc.Config.Validate(); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	return teardown.Run(ctx, teardown.Options{
		Config:            rc.Config,
		Log:               rc.Logger,
		Az:                rc.Az,
		Sub:               deploy.New(rc.Az, rc.Logger),
		PurgeVault:        *purgeVault,
		Shared:            *shared,
		Yes:               rc.Yes,
		DryRun:            dryRunRequested,
		AllowSharedDelete: *allowShared || *shared,
	})
}

// parseFlags returns -1 when parsing succeeded, or an exit code.
func parseFlags(fs *flag.FlagSet, args []string) int {
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	return -1
}

// parseInterspersed parses flags that appear before or after positional
// arguments, mirroring argparse. It returns the positional arguments and -1
// on success, or an exit code.
func parseInterspersed(fs *flag.FlagSet, args []string) ([]string, int) {
	var positional []string
	rest := args
	for len(rest) > 0 {
		if err := fs.Parse(rest); err != nil {
			if errors.Is(err, flag.ErrHelp) {
				return nil, 0
			}
			return nil, 2
		}
		rest = fs.Args()
		if len(rest) == 0 {
			break
		}
		positional = append(positional, rest[0])
		rest = rest[1:]
	}
	return positional, -1
}

func publishCommand(ctx context.Context, rc *RunContext, args []string) int {
	if len(args) == 0 && deploy.IsTTY(rc.Stdin) {
		args = publishMenu(rc)
	}
	fs := flag.NewFlagSet("publish", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	outputs := fs.String("outputs", "", "alternate outputs file")
	ignoreCache := fs.Bool("ignore-cache", false, "ignore cached publish results")
	fs.BoolVar(ignoreCache, "no-cache", false, "ignore cached publish results")
	clearCache := fs.Bool(commandClearCache, false, "delete the publish cache first")
	dryRun := fs.Bool(dryRunFlag, false, "mock mutating commands")
	positional, code := parseInterspersed(fs, args)
	if code >= 0 {
		return code
	}
	target := "all"
	if len(positional) > 0 {
		target = positional[0]
	}
	if *dryRun {
		rc.Logger.SetDryRun(true)
	}
	if err := rc.Config.Validate(); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	if *clearCache && !rc.Logger.DryRun() {
		_ = os.Remove(rc.Config.PublishCachePath())
	}
	return publish.Run(ctx, publish.Options{
		Config:      rc.Config,
		Log:         rc.Logger,
		Az:          rc.Az,
		OutputsPath: *outputs,
		IgnoreCache: *ignoreCache,
	}, target)
}

func publishMenu(rc *RunContext) []string {
	return promptMenu(rc, "What would you like to publish?", "all - bff, web", "bff", "web")
}

func workspaceReleaseCommand(ctx context.Context, rc *RunContext, args []string) int {
	if len(args) == 0 {
		rc.Logger.Error("Usage: memwell workspace-release publish --base-sha <sha> --head-sha <sha> [--dry-run]\n       memwell workspace-release pr-body --base-sha <sha> --head-sha <sha>")
		return 2
	}
	switch args[0] {
	case "publish":
		return workspaceReleasePublishCommand(ctx, rc, args[1:])
	case "pr-body":
		return workspaceReleasePRBodyCommand(ctx, rc, args[1:])
	default:
		rc.Logger.Error("Usage: memwell workspace-release publish --base-sha <sha> --head-sha <sha> [--dry-run]\n       memwell workspace-release pr-body --base-sha <sha> --head-sha <sha>")
		return 2
	}
}

func workspaceReleasePublishCommand(ctx context.Context, rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("workspace-release publish", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	baseSHA := fs.String("base-sha", "", "commit before the merged release PR")
	headSHA := fs.String("head-sha", "", "merged release commit")
	dryRun := fs.Bool(dryRunFlag, false, "show tags and releases without creating them")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	if fs.NArg() != 0 {
		rc.Logger.Error("workspace-release publish does not accept positional arguments")
		return 2
	}
	if *baseSHA == "" || *headSHA == "" {
		rc.Logger.Error("workspace-release publish requires --base-sha and --head-sha")
		return 2
	}

	if *dryRun || rc.DryRun {
		rc.Logger.SetDryRun(true)
	}
	if err := workspace_release.Publish(ctx, workspace_release.Options{
		Root:    rc.Config.Root,
		BaseSHA: *baseSHA,
		HeadSHA: *headSHA,
		DryRun:  *dryRun || rc.DryRun,
		Out:     rc.Stdout,
		Runner:  rc.ReleaseRunner,
	}); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	return 0
}

func workspaceReleasePRBodyCommand(ctx context.Context, rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("workspace-release pr-body", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	baseSHA := fs.String("base-sha", "", "commit before the release PR")
	headSHA := fs.String("head-sha", "", "release commit")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	if fs.NArg() != 0 {
		rc.Logger.Error("workspace-release pr-body does not accept positional arguments")
		return 2
	}
	if *baseSHA == "" || *headSHA == "" {
		rc.Logger.Error("workspace-release pr-body requires --base-sha and --head-sha")
		return 2
	}

	body, err := workspace_release.PullRequestBody(ctx, workspace_release.Options{
		Root:    rc.Config.Root,
		BaseSHA: *baseSHA,
		HeadSHA: *headSHA,
		Runner:  rc.ReleaseRunner,
	})
	if err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	fmt.Fprint(rc.Stdout, body)
	return 0
}

func backupCommand(ctx context.Context, rc *RunContext, args []string) int {
	target := "verify"
	if len(args) > 0 {
		target = args[0]
	}
	if target != "verify" {
		rc.Logger.Error("Unknown backup target: " + target + " (expected verify)")
		return 2
	}
	if err := rc.Config.Validate(); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	return backup.RunVerify(ctx, backup.Options{Config: rc.Config, Log: rc.Logger, Az: rc.Az})
}

func costCommand(ctx context.Context, rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("cost", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	days := fs.Int("days", 30, "number of days to query")
	format := fs.String("format", "text", "output format: text, json or markdown")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	return cost.Run(ctx, cost.Options{
		Config: rc.Config,
		Log:    rc.Logger,
		Az:     rc.Az,
		Out:    rc.Stdout,
		Days:   *days,
		Format: *format,
	})
}

func clearCacheCommand(rc *RunContext, args []string) int {
	fs := flag.NewFlagSet(commandClearCache, flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	positional, code := parseInterspersed(fs, args)
	if code >= 0 {
		return code
	}
	target := "all"
	if len(positional) > 0 {
		target = positional[0]
	}
	return clearcache.Run(clearcache.Options{Config: rc.Config, Out: rc.Stdout, Err: rc.Stderr}, target)
}

func generateEnvCommand(ctx context.Context, rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("generate-env", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	baseName := fs.String("base-name", "", "base resource name")
	environment := fs.String("environment", "", "dev, staging, prod or legacy test")
	location := fs.String("location", "", "Azure region")
	force := fs.Bool("force", false, "replace an existing .env")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	return generateenv.Run(ctx, generateenv.Options{
		Config:   rc.Config,
		Log:      rc.Logger,
		Az:       rc.Az,
		LookPath: lookPath(rc),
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
  backup verify   Verify Cosmos/Key Vault/Blob backup and soft-delete settings
  cost            Report Azure cost by environment/resource/meter (--days N --format text|json|markdown)
  clear-cache     Remove provision/publish caches (all|provision|publish)
  generate-env    Generate .env from .env.example
  validate        Compile/lint/format Bicep or probe resources/telemetry (bicep|resources|telemetry)
  teardown        Delete the environment resource group (--purge-vault, --shared)
  publish         Publish artifacts (all|bff|web)
  identity        Configure/reconcile Entra External ID via Microsoft Graph (bootstrap|reconcile|status)
  workspace-release publish  Create tags and GitHub Releases after merge
  workspace-release pr-body  Render the release PR description from a commit range
  seed            Seed Cosmos DB with synthetic sample data
  owner bootstrap Initialize the explicit initial-owner bootstrap record
  owner status    Inspect recorded owner bootstrap/membership state (read-only)
  owner repair    Guarded repair of missing/inconsistent owner state
  verify-seed     Verify the seeded data (read-only)
  summarize-coverage  Render coverage reports as a Markdown table
  visual-diff compare  Compare screenshot directories and render an HTML diff report
  visual-diff summary  Append a visual diff summary from results JSON
  screenshot-report build  Build a generic manifest and assets from screenshots
  screenshot-report baseline  Select and download a baseline screenshot artifact
  screenshot-report assemble  Assemble a Pages site snapshot with report pruning
  version         Print the version
  help            Show this help
`)
}

type publishAdapter struct{ opts publish.Options }

func (p publishAdapter) BFF(ctx context.Context, ignoreCache bool) int {
	opts := p.opts
	opts.IgnoreCache = ignoreCache
	return publish.PublishBFF(ctx, opts)
}

func (p publishAdapter) Web(ctx context.Context) int { return publish.PublishWeb(ctx, p.opts) }

type validateAdapter struct{ opts validate.Options }

func (v validateAdapter) Resources(ctx context.Context) int {
	return validate.RunResources(ctx, v.opts)
}

type ownerFlags struct {
	dryRun      *bool
	yes         *bool
	replace     *bool
	jsonOut     *bool
	provider    *string
	userID      *string
	householdID *string
	staleAfter  *time.Duration
}

func defineOwnerFlags(subcommand string, fs *flag.FlagSet) (ownerFlags, bool) {
	flags := ownerFlags{
		dryRun: fs.Bool(dryRunFlag, false, "inspect state without writing"),
		yes:    fs.Bool("yes", false, skipConfirmationUsage),
	}
	fs.BoolVar(flags.yes, "y", false, skipConfirmationUsage)
	fs.BoolVar(flags.yes, nonInteractiveFlag, false, skipConfirmationUsage)
	switch subcommand {
	case "bootstrap":
		flags.provider = fs.String("identity-provider", "", "identity provider (e.g. aad, github)")
		flags.userID = fs.String("user-id", "", "verified SWA userId")
	case "status":
		flags.jsonOut = fs.Bool("json", false, "emit machine-readable JSON status")
	case "repair":
		flags.provider = fs.String("identity-provider", "", "identity provider (e.g. aad, github)")
		flags.userID = fs.String("user-id", "", "verified SWA userId")
		flags.householdID = fs.String("household", "", "explicit household id for membership repair")
		flags.replace = fs.Bool("replace", false, "explicitly replace an unconsumed/claimed identity configuration")
		flags.staleAfter = fs.Duration("stale-after", 0, "minimum age before an interrupted initialization may be reconciled (default 2m)")
	default:
		return flags, false
	}
	return flags, true
}

func hasOwnerIdentity(subcommand string, flags ownerFlags) bool {
	if subcommand == "status" {
		return true
	}
	return flags.provider != nil && flags.userID != nil &&
		strings.TrimSpace(*flags.provider) != "" && strings.TrimSpace(*flags.userID) != ""
}

func buildOwnerOptions(rc *RunContext, subcommand string, flags ownerFlags, store owner.Store) owner.Options {
	opts := owner.Options{
		Command: subcommand,
		Log:     rc.Logger,
		Out:     rc.Stdout,
		Store:   store,
		Yes:     *flags.yes,
	}
	if flags.provider != nil {
		opts.IdentityProvider = *flags.provider
	}
	if flags.userID != nil {
		opts.UserID = *flags.userID
	}
	if flags.householdID != nil {
		opts.HouseholdID = *flags.householdID
	}
	if flags.replace != nil {
		opts.Replace = *flags.replace
	}
	if flags.jsonOut != nil {
		opts.JSON = *flags.jsonOut
	}
	if flags.staleAfter != nil {
		opts.StaleAfter = *flags.staleAfter
	}
	return opts
}

func ownerCommand(ctx context.Context, rc *RunContext, args []string) int {
	if len(args) == 0 {
		rc.Logger.Error("Usage: memwell owner bootstrap|status|repair [options]")
		return 2
	}
	subcommand := args[0]
	fs := flag.NewFlagSet("owner "+subcommand, flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	flags, ok := defineOwnerFlags(subcommand, fs)
	if !ok {
		rc.Logger.Error("Unknown owner command: " + subcommand + " (expected bootstrap, status or repair)")
		return 2
	}
	positional, code := parseInterspersed(fs, args[1:])
	if code >= 0 {
		return code
	}
	if len(positional) > 0 {
		rc.Logger.Error("Unexpected argument for owner " + subcommand + ": " + positional[0])
		return 2
	}
	if *flags.dryRun {
		rc.Logger.SetDryRun(true)
	}
	if *flags.yes {
		rc.Yes = true
	}
	if !hasOwnerIdentity(subcommand, flags) {
		rc.Logger.Error("--identity-provider and --user-id are required for owner " + subcommand + ".")
		return 2
	}
	if err := rc.Config.ValidateBaseName(); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	store, err := owner.NewCosmosStore(rc.Config.CosmosEndpoint, rc.Config.CosmosDatabase)
	if err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	defer store.Close()
	return owner.Run(ctx, buildOwnerOptions(rc, subcommand, flags, store))
}
func newOwnerProvisionRunner(rc *RunContext) func(context.Context, config.Config, *log.Logger, string, string) int {
	return func(ctx context.Context, cfg config.Config, logger *log.Logger, provider, userID string) int {
		store, err := owner.NewCosmosStore(cfg.CosmosEndpoint, cfg.CosmosDatabase)
		if err != nil {
			logger.Error(err.Error())
			return 1
		}
		defer store.Close()
		return owner.Run(ctx, owner.Options{
			Command:          "bootstrap",
			Log:              logger,
			Out:              rc.Stdout,
			Store:            store,
			IdentityProvider: provider,
			UserID:           userID,
			Yes:              rc.Yes,
		})
	}
}

func provisionCommand(ctx context.Context, rc *RunContext, args []string) int {
	if len(args) == 0 && deploy.IsTTY(rc.Stdin) {
		args = provisionMenu(rc)
	}
	fs := flag.NewFlagSet("provision", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	action := fs.String("action", "create", "create or what-if")
	bicepOnly := fs.Bool("bicep-only", false, "submit Bicep only")
	deploymentMode := fs.String("deployment-mode", "all", "all or databases")
	only := fs.String("only", "", "foundation, databases or functions")
	ignoreCache := fs.Bool("ignore-cache", false, ignoreCacheUsage)
	fs.BoolVar(ignoreCache, "no-cache", false, ignoreCacheUsage)
	fs.BoolVar(ignoreCache, "skip-cache", false, ignoreCacheUsage)
	fs.BoolVar(ignoreCache, "force", false, ignoreCacheUsage)
	skipVerify := fs.Bool("skip-verify", false, "skip post-deploy validation")
	skipPreflight := fs.Bool("skip-preflight", false, "skip prerequisite checks")
	initialOwnerProvider := fs.String("initial-owner-provider", "", "identity provider for initial-owner bootstrap (e.g. aad)")
	initialOwnerUserID := fs.String("initial-owner-user-id", "", "verified SWA userId for initial-owner bootstrap")
	bootstrapIdentity := fs.Bool("bootstrap-identity", false, "explicitly authorize idempotent Entra External ID bootstrap before provisioning (requires --admin-consent and --reconcile-identity for web publish)")
	adminConsent := fs.Bool("admin-consent", false, "explicitly authorize the administrator consent grant during identity bootstrap")
	reconcileIdentity := fs.Bool("reconcile-identity", false, "explicitly reconcile Entra SPA redirect/logout URLs and CORS/runtime settings before publish")
	rotateOperatorCertificate := fs.Bool("rotate-operator-certificate", false, "explicitly rotate the MemoryWell identity operator certificate during bootstrap without altering unrelated credentials")
	yes := fs.Bool("yes", false, skipConfirmationUsage)
	fs.BoolVar(yes, "y", false, skipConfirmationUsage)
	fs.BoolVar(yes, nonInteractiveFlag, false, skipConfirmationUsage)
	fs.BoolVar(yes, "ci", false, skipConfirmationUsage)
	clearCache := fs.Bool(commandClearCache, false, "delete provision and publish caches first")
	dryRun := fs.Bool(dryRunFlag, false, "mock mutating commands")
	positional, code := parseInterspersed(fs, args)
	if code >= 0 {
		return code
	}
	target := "all"
	if len(positional) > 0 {
		target = positional[0]
	}
	if *dryRun {
		rc.Logger.SetDryRun(true)
	}
	if *yes {
		rc.Yes = true
	}
	if *clearCache && !rc.Logger.DryRun() {
		_ = os.Remove(rc.Config.ProvisionCachePath())
		_ = os.Remove(rc.Config.PublishCachePath())
	}

	sub := deploy.New(rc.Az, rc.Logger)
	publishOpts := publish.Options{
		Config: rc.Config, Log: rc.Logger, Az: rc.Az,
		IgnoreCache: *ignoreCache,
	}
	checkOpts := check.Options{Config: rc.Config, Log: rc.Logger, Az: rc.Az, Sub: sub}
	validateOpts := validate.Options{
		Config: rc.Config, Log: rc.Logger, Az: rc.Az,
		Checker: groupChecker{opts: checkOpts},
	}
	return provision.Run(ctx, provision.Options{
		Config:                    rc.Config,
		Log:                       rc.Logger,
		Az:                        rc.Az,
		Sub:                       sub,
		Publisher:                 publishAdapter{opts: publishOpts},
		Validator:                 validateAdapter{opts: validateOpts},
		Stdin:                     rc.Stdin,
		Yes:                       rc.Yes,
		Action:                    *action,
		BicepOnly:                 *bicepOnly,
		DeploymentMode:            *deploymentMode,
		Only:                      *only,
		IgnoreCache:               *ignoreCache,
		SkipVerify:                *skipVerify,
		SkipPreflight:             *skipPreflight,
		ClearCache:                *clearCache,
		OwnerProvider:             *initialOwnerProvider,
		OwnerUserID:               *initialOwnerUserID,
		BootstrapIdentity:         *bootstrapIdentity,
		AdminConsent:              *adminConsent,
		ReconcileIdentity:         *reconcileIdentity,
		RotateOperatorCertificate: *rotateOperatorCertificate,
		OwnerRunner:               newOwnerProvisionRunner(rc),
		IdentityBootstrapper:      newIdentityBootstrapRunner(rc),
		IdentityReconciler:        newIdentityReconcileRunner(rc),
	}, target)
}

func newIdentityBootstrapRunner(rc *RunContext) func(context.Context, config.Config, *log.Logger, provision.IdentityAction) int {
	return func(ctx context.Context, cfg config.Config, logger *log.Logger, action provision.IdentityAction) int {
		return identity.Run(ctx, identity.Options{
			Config:                    cfg,
			Log:                       logger,
			Az:                        rc.Az,
			Command:                   identity.CommandBootstrap,
			Authorize:                 true,
			AdminConsent:              action.AdminConsent,
			WebOrigin:                 strings.TrimSpace(action.WebOrigin),
			RotateOperatorCertificate: action.RotateOperatorCertificate,
		})
	}
}

func newIdentityReconcileRunner(rc *RunContext) func(context.Context, config.Config, *log.Logger, provision.IdentityAction) int {
	return func(ctx context.Context, cfg config.Config, logger *log.Logger, action provision.IdentityAction) int {
		return identity.Run(ctx, identity.Options{
			Config:    cfg,
			Log:       logger,
			Az:        rc.Az,
			Command:   identity.CommandReconcile,
			Authorize: true,
			WebOrigin: strings.TrimSpace(action.WebOrigin),
		})
	}
}

func identityCommand(ctx context.Context, rc *RunContext, args []string) int {
	if len(args) == 0 {
		rc.Logger.Error("Usage: memwell identity bootstrap|reconcile|status [options]")
		return 2
	}
	subcommand := args[0]
	switch subcommand {
	case identity.CommandBootstrap, identity.CommandReconcile, identity.CommandStatus:
	default:
		rc.Logger.Error("Unknown identity command: " + subcommand + " (expected bootstrap, reconcile or status)")
		return 2
	}
	fs := flag.NewFlagSet("identity "+subcommand, flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	dryRun := fs.Bool(dryRunFlag, false, "plan Graph changes without mutating resources or local state")
	authorize := fs.Bool("authorize", false, "explicitly authorize privileged Microsoft Graph mutations")
	adminConsent := fs.Bool("admin-consent", false, "explicitly authorize administrator consent grant for the browser scope")
	webOrigin := fs.String("web-origin", "", "HTTPS Static Web App origin for SPA redirect/logout reconciliation")
	outputs := fs.String("outputs", "", "alternate outputs file")
	jsonOut := fs.Bool("json", false, "emit machine-readable status JSON")
	rotateOperatorCertificate := fs.Bool("rotate-operator-certificate", false, "explicitly rotate the MemoryWell identity operator certificate without altering unrelated credentials")
	const nonAuthorizingUsage = "accepted for compatibility; does not authorize identity mutations"
	yes := fs.Bool("yes", false, nonAuthorizingUsage)
	fs.BoolVar(yes, "y", false, nonAuthorizingUsage)
	fs.BoolVar(yes, nonInteractiveFlag, false, nonAuthorizingUsage)
	positional, code := parseInterspersed(fs, args[1:])
	if code >= 0 {
		return code
	}
	if len(positional) > 0 {
		rc.Logger.Error("Unexpected argument for identity " + subcommand + ": " + positional[0])
		return 2
	}
	dryRunRequested := *dryRun || rc.DryRun
	if rc.Logger.DryRun() {
		// Identity dry-run still performs read-only Graph/token inspection so the
		// plan is accurate; the package itself blocks every mutation.
		rc.Logger.SetDryRun(false)
		defer rc.Logger.SetDryRun(true)
	}
	return identity.Run(ctx, identity.Options{
		Config:                    rc.Config,
		Log:                       rc.Logger,
		Az:                        rc.Az,
		OutputsPath:               *outputs,
		Command:                   subcommand,
		DryRun:                    dryRunRequested,
		Authorize:                 *authorize,
		AdminConsent:              *adminConsent,
		WebOrigin:                 *webOrigin,
		JSON:                      *jsonOut,
		RotateOperatorCertificate: *rotateOperatorCertificate,
	})
}

func provisionMenu(rc *RunContext) []string {
	return promptMenu(rc, "What would you like to provision?",
		"all - shared + environment (default)",
		"shared - shared resource group + budget",
		"env - environment resource group",
	)
}

func promptMenu(rc *RunContext, title string, options ...string) []string {
	fmt.Fprintln(rc.Stderr, title)
	for index, option := range options {
		fmt.Fprintf(rc.Stderr, "  %d) %s\n", index+1, option)
	}
	fmt.Fprint(rc.Stderr, "Choice [1]: ")
	line, _ := bufio.NewReader(rc.Stdin).ReadString('\n')
	choice := strings.TrimSpace(line)
	for index, option := range options {
		if choice == strconv.Itoa(index+1) || choice == strings.Fields(option)[0] {
			return []string{strings.Fields(option)[0]}
		}
	}
	return []string{strings.Fields(options[0])[0]}
}

type seedStores struct {
	cosmos *seed.CosmosClientStore
}

func (s *seedStores) close(ctx context.Context) {
	_ = ctx
	s.cosmos.Close()
}

func openSeedStores(ctx context.Context, rc *RunContext) (*seedStores, int) {
	_ = ctx
	cosmos, err := seed.NewCosmosStore(rc.Config.CosmosEndpoint, rc.Config.CosmosDatabase)
	if err != nil {
		rc.Logger.Error(err.Error())
		return nil, 1
	}
	return &seedStores{cosmos: cosmos}, 0
}

func seedCommand(ctx context.Context, rc *RunContext) int {
	if rc.Logger.DryRun() {
		rc.Logger.Error("seed does not support --dry-run: it writes to Cosmos DB.")
		return 2
	}
	if err := rc.Config.ValidateBaseName(); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	stores, code := openSeedStores(ctx, rc)
	if stores == nil {
		return code
	}
	defer stores.close(ctx)
	return seed.Run(ctx, seed.Options{
		Config: rc.Config, Log: rc.Logger, Cosmos: stores.cosmos,
	})
}

func verifySeedCommand(ctx context.Context, rc *RunContext) int {
	if err := rc.Config.ValidateBaseName(); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	stores, code := openSeedStores(ctx, rc)
	if stores == nil {
		return code
	}
	defer stores.close(ctx)
	return verifyseed.Run(ctx, verifyseed.Options{
		Log:          rc.Logger,
		Cosmos:       stores.cosmos,
		MemoryID:     seed.MemoryID,
		HouseholdID:  seed.HouseholdID,
		ChronicleIDs: seed.ChronicleIDs,
	})
}

func coverageCommand(rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("summarize-coverage", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	label := fs.String("label", "Test", "label shown in the summary heading")
	jsonPath := fs.String("json", "", "write a versioned JSON summary to this path")
	paths, code := parseInterspersed(fs, args)
	if code >= 0 {
		return code
	}
	if *jsonPath != "" {
		if err := coverage.WriteJSON(*label, paths, *jsonPath); err != nil {
			rc.Logger.Error("write coverage JSON: " + err.Error())
			return 1
		}
	}
	return coverage.Run(*label, paths, rc.Stdout)
}

func visualDiffCommand(rc *RunContext, args []string) int {
	if len(args) == 0 {
		rc.Logger.Error("Usage: memwell visual-diff compare|summary [options]")
		return 2
	}
	switch args[0] {
	case "compare":
		return visualDiffCompareCommand(rc, args[1:])
	case "summary":
		return visualDiffSummaryCommand(rc, args[1:])
	default:
		rc.Logger.Error("Usage: memwell visual-diff compare|summary [options]")
		return 2
	}
}

func visualDiffCompareCommand(rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("visual-diff compare", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	current := fs.String("current", "dist/.playwright/screenshots", "current screenshot directory")
	baseline := fs.String("baseline", "", "baseline screenshot directory")
	output := fs.String("output", "dist/.playwright/visual-diff", "diff output directory")
	results := fs.String("results", "", "comparison results JSON path")
	baselineLabel := fs.String("baseline-label", "", "human-readable baseline description")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	if err := visualdiff.Compare(visualdiff.CompareOptions{
		Current:       *current,
		Baseline:      *baseline,
		Output:        *output,
		Results:       *results,
		BaselineLabel: *baselineLabel,
		Out:           rc.Stdout,
	}); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	return 0
}

func visualDiffSummaryCommand(rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("visual-diff summary", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	results := fs.String("results", "", "comparison results JSON path")
	reportURL := fs.String("report-url", "index.html", "link target for the diff report")
	galleryURL := fs.String("gallery-url", "", "link target for the screenshot gallery")
	summaryFile := fs.String("summary-file", "", "append the summary to this file")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	if *results == "" {
		rc.Logger.Error("visual-diff summary requires --results")
		return 2
	}
	if err := visualdiff.AppendSummary(visualdiff.SummaryOptions{
		Results:     *results,
		ReportURL:   *reportURL,
		GalleryURL:  *galleryURL,
		SummaryFile: *summaryFile,
		Out:         rc.Stdout,
	}); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	return 0
}

func screenshotReportCommand(rc *RunContext, args []string) int {
	if len(args) == 0 {
		rc.Logger.Error("Usage: memwell screenshot-report build|baseline|assemble [options]")
		return 2
	}
	switch args[0] {
	case "build":
		return screenshotReportBuildCommand(rc, args[1:])
	case "baseline":
		return screenshotReportBaselineCommand(rc, args[1:])
	case "assemble":
		return screenshotReportAssembleCommand(rc, args[1:])
	default:
		rc.Logger.Error("Usage: memwell screenshot-report build|baseline|assemble [options]")
		return 2
	}
}

func screenshotReportBuildCommand(rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("screenshot-report build", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	current := fs.String("current", "dist/.playwright/screenshots", "current screenshot directory")
	diffDir := fs.String("diff-dir", "", "visual-diff output directory")
	results := fs.String("results", "dist/.playwright/visual-diff/results.json", "visual-diff results JSON")
	appDir := fs.String("app-dir", "", "built screenshot report app directory")
	output := fs.String("output", "dist/screenshot-report/report", "report output directory")
	baselineLabel := fs.String("baseline-label", "", "human-readable baseline description")
	metadataFile := fs.String("metadata", "", "optional report provenance metadata JSON")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	if fs.NArg() != 0 {
		rc.Logger.Error("screenshot-report build does not accept positional arguments")
		return 2
	}
	var metadata *screenshotreport.ReportMetadata
	if *metadataFile != "" {
		loaded, err := screenshotreport.LoadReportMetadata(*metadataFile)
		if err != nil {
			rc.Logger.Error(err.Error())
			return 1
		}
		metadata = loaded
	}
	if _, err := screenshotreport.BuildWebReport(screenshotreport.BuildOptions{
		Current:       *current,
		DiffDir:       *diffDir,
		Results:       *results,
		AppDir:        *appDir,
		Output:        *output,
		BaselineLabel: *baselineLabel,
		Metadata:      metadata,
		Out:           rc.Stdout,
	}); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	return 0
}

func screenshotReportBaselineCommand(rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("screenshot-report baseline", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	workflows := fs.String("workflows", "nightly-e2e.yml,nightly-web-screenshots.yml,ci.yml", "comma-separated workflows to inspect")
	branch := fs.String("branch", "main", "baseline branch")
	artifact := fs.String("artifact", "web-screenshots", "artifact name containing screenshots")
	destination := fs.String("destination", "dist/.playwright/baseline-screenshots", "baseline destination directory")
	repository := fs.String("repository", os.Getenv("GITHUB_REPOSITORY"), "owner/repo used for GitHub API requests")
	excludeRunID := fs.Int64("exclude-run-id", envInt64("GITHUB_RUN_ID"), "current run ID to skip")
	maxRuns := fs.Int("max-runs", 30, "maximum completed runs to inspect per workflow")
	outputJSON := fs.String("output-json", "", "write baseline selection JSON to this file")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	if fs.NArg() != 0 {
		rc.Logger.Error("screenshot-report baseline does not accept positional arguments")
		return 2
	}
	var workflowList []string
	for _, value := range strings.Split(*workflows, ",") {
		if trimmed := strings.TrimSpace(value); trimmed != "" {
			workflowList = append(workflowList, trimmed)
		}
	}
	if len(workflowList) == 0 {
		rc.Logger.Error("screenshot-report baseline requires at least one --workflows entry")
		return 2
	}
	selection, err := screenshotreport.SelectBaseline(context.Background(), screenshotreport.BaselineOptions{
		Workflows:    workflowList,
		Branch:       *branch,
		ArtifactName: *artifact,
		Destination:  *destination,
		Repository:   *repository,
		ExcludeRunID: *excludeRunID,
		MaxRuns:      *maxRuns,
	})
	if err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	if *outputJSON != "" {
		if err := screenshotreport.WriteBaselineSelection(*outputJSON, selection); err != nil {
			rc.Logger.Error(err.Error())
			return 1
		}
	}
	fmt.Fprintf(rc.Stdout, "Baseline screenshots: %s (%s)\n", selection.Label, selection.Status)
	return 0
}

func envInt64(name string) int64 {
	value := strings.TrimSpace(os.Getenv(name))
	if value == "" {
		return 0
	}
	parsed, err := strconv.ParseInt(value, 10, 64)
	if err != nil {
		return 0
	}
	return parsed
}

func screenshotReportAssembleCommand(rc *RunContext, args []string) int {
	fs := flag.NewFlagSet("screenshot-report assemble", flag.ContinueOnError)
	fs.SetOutput(rc.Stderr)
	site := fs.String("site", "", "existing site snapshot directory")
	report := fs.String("report", "", "new report directory")
	output := fs.String("output", "", "assembled site output directory")
	kind := fs.String("kind", "nightly", "report kind: nightly or pr")
	prNumber := fs.Int("pr", 0, "pull request number for pr reports")
	maxPRs := fs.Int("max-prs", screenshotreport.DefaultMaxPRs, "number of PR reports to retain")
	updatedAt := fs.String("updated-at", "", "RFC3339 publication timestamp")
	runURL := fs.String("run-url", "", "workflow run URL shown in the root index")
	if code := parseFlags(fs, args); code >= 0 {
		return code
	}
	if fs.NArg() != 0 {
		rc.Logger.Error("screenshot-report assemble does not accept positional arguments")
		return 2
	}
	if *report == "" || *output == "" {
		rc.Logger.Error("screenshot-report assemble requires --report and --output")
		return 2
	}
	var timestamp time.Time
	if *updatedAt != "" {
		parsed, err := time.Parse(time.RFC3339, *updatedAt)
		if err != nil {
			rc.Logger.Error("--updated-at must be an RFC3339 timestamp")
			return 2
		}
		timestamp = parsed
	}
	if err := screenshotreport.AssembleSite(screenshotreport.AssembleOptions{
		Site:      *site,
		Report:    *report,
		Output:    *output,
		Kind:      *kind,
		PRNumber:  *prNumber,
		MaxPRs:    *maxPRs,
		UpdatedAt: timestamp,
		RunURL:    *runURL,
		Out:       rc.Stdout,
	}); err != nil {
		rc.Logger.Error(err.Error())
		return 1
	}
	return 0
}
