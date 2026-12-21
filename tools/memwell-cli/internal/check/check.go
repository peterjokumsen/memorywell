// Package check reports MemoryWell provisioning state and validates the
// logging backends.
package check

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// Exit codes for single-group state checks.
const (
	ExitAbsent       = 0
	ExitNotSucceeded = 1
	ExitAllSucceeded = 2
	ExitUsage        = 64
)

const provisioningState = "provisioningState"

const queryFlag = "--query"

// Options are the dependencies for one check invocation.
type Options struct {
	Config config.Config
	Log    *log.Logger
	Az     az.Runner
	Sub    *deploy.Deployment
}

type stateOptions struct {
	auto       bool
	envOnly    bool
	sharedOnly bool
	rgOnly     string
	summary    bool
	explicit   bool
}

type resourceState struct {
	name  string
	state string
}

type groupReport struct {
	state     string
	resources []resourceState
}

// Run dispatches `check [state|logging]`.
func Run(ctx context.Context, opts Options, args []string) int {
	target := "state"
	if len(args) > 0 && (args[0] == "state" || args[0] == "logging") {
		target, args = args[0], args[1:]
	}
	if target == "logging" {
		return RunLogging(opts)
	}
	return RunState(ctx, opts, args)
}

// RunLogging exercises every logging level.
func RunLogging(opts Options) int {
	opts.Log.Step("check-logging: validating logging backends")
	opts.Log.Info("info line")
	opts.Log.Success("success line")
	opts.Log.Warn("warn line")
	opts.Log.Error("error line")
	opts.Log.Debug("debug line")
	opts.Log.Success("Logging self-check passed.")
	return 0
}

// RunState checks resource groups and their resources.
func RunState(ctx context.Context, opts Options, args []string) int {
	parsed, code, done := parseStateArgs(opts, args)
	if done {
		return code
	}
	if parsed.rgOnly != "" {
		opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))
		return RunSingleGroup(ctx, opts, parsed.rgOnly, parsed.summary)
	}

	opts.Log.InitCommandLog("check-state")
	opts.Log.Step("Setting subscription...")
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))

	overall := 0
	groups, done := resolveGroups(ctx, opts, parsed)
	if done {
		return 0
	}
	collected := map[string]groupReport{}
	for _, rg := range groups {
		collected[rg] = collectGroup(ctx, opts, rg, &overall)
	}

	renderReport(opts, parsed, groups, collected)

	opts.Log.Step("Summary")
	if overall == 0 {
		opts.Log.Success("Check complete: everything Succeeded.")
	} else {
		opts.Log.Error("Check complete: something is not Succeeded (see above).")
	}
	return overall
}

// resolveGroups returns the groups to inspect, or done=true when there is
// nothing deployed.
func resolveGroups(ctx context.Context, opts Options, parsed *stateOptions) (groups []string, done bool) {
	if !parsed.auto {
		if !parsed.sharedOnly {
			groups = append(groups, opts.Config.RGName)
		}
		if !parsed.envOnly {
			groups = append(groups, opts.Config.SharedRGName)
		}
		return dedupe(groups), false
	}
	result := opts.Az.Capture(ctx, az.AZ(
		"group", "list", queryFlag,
		fmt.Sprintf("[?starts_with(name, 'rg-%s-')].name", opts.Config.BaseName),
		"-o", "tsv",
	), false)
	for _, line := range strings.Split(result.Stdout, "\n") {
		if strings.TrimSpace(line) != "" {
			groups = append(groups, strings.TrimSpace(line))
		}
	}
	if len(groups) == 0 {
		opts.Log.Info("No resource groups found matching rg-" + opts.Config.BaseName + "-*")
		opts.Log.Success("Check complete: nothing deployed yet.")
		return nil, true
	}
	opts.Log.Info(fmt.Sprintf("Found %d group(s): %s", len(groups), strings.Join(groups, " ")))
	return groups, false
}

// RunSingleGroup is the quiet `--rg` report used by teardown verification.
func RunSingleGroup(ctx context.Context, opts Options, rg string, summary bool) int {
	overall := 0
	report := collectGroup(ctx, opts, rg, &overall)
	opts.Log.Step("Resource group " + rg)
	if report.state == "absent" {
		opts.Log.Info("not found (deleted or never created)")
		if summary {
			opts.Log.Summary(fmt.Sprintf("### %s — gone (deleted or never created)", rg))
		}
		return ExitAbsent
	}
	printGroupReport(opts, report)
	if summary {
		opts.Log.Summary(groupSummary(rg, report))
	}
	return groupExitCode(report.state, overall)
}

func printGroupReport(opts Options, report groupReport) {
	width := nameWidth(report.resources)
	printStateLine(opts, provisioningState, report.state, width)
	opts.Log.Info("  Resources:")
	for _, resource := range report.resources {
		printStateLine(opts, resource.name, resource.state, width)
	}
}

func groupSummary(rg string, report groupReport) string {
	var block strings.Builder
	fmt.Fprintf(&block, "### %s at %s UTC\n\n| Resource | State |\n| --- | --- |\n| _resource group_ | %s |",
		rg, time.Now().UTC().Format("15:04:05"), report.state)
	for _, resource := range report.resources {
		state := resource.state
		if state == "" {
			state = "unknown"
		}
		fmt.Fprintf(&block, "\n| %s | %s |", resource.name, state)
	}
	return block.String()
}

func groupExitCode(state string, overall int) int {
	if overall == 0 && state != "Succeeded" && state != "n/a" {
		overall = 1
	}
	switch {
	case overall == 0 && state == "Succeeded":
		return ExitAllSucceeded
	case state != "Succeeded", overall == 1:
		return ExitNotSucceeded
	default:
		return ExitAllSucceeded
	}
}

func parseStateArgs(opts Options, args []string) (*stateOptions, int, bool) {
	parsed := &stateOptions{}
	for i := 0; i < len(args); i++ {
		switch arg := args[i]; {
		case arg == "--auto":
			parsed.auto = true
		case arg == "--env-only":
			parsed.envOnly, parsed.explicit = true, true
		case arg == "--shared-only":
			parsed.sharedOnly, parsed.explicit = true, true
		case arg == "--summary":
			parsed.summary = true
		case arg == "--rg":
			if i+1 >= len(args) {
				opts.Log.Error("--rg needs a resource group name")
				return nil, ExitUsage, true
			}
			parsed.rgOnly, parsed.explicit = args[i+1], true
			i++
		case strings.HasPrefix(arg, "--rg="):
			parsed.rgOnly, parsed.explicit = strings.TrimPrefix(arg, "--rg="), true
		case arg == "-h" || arg == "--help":
			fmt.Fprintln(opts.Log.Data(), "Usage: memwell check state [options]")
			return nil, 0, true
		default:
			opts.Log.Error("Unknown argument: " + arg)
			return nil, ExitUsage, true
		}
	}
	if !parsed.explicit {
		parsed.auto = true
	}
	if code := validateStateOptions(opts, parsed, args); code != 0 {
		return nil, code, true
	}
	return parsed, 0, false
}

func validateStateOptions(opts Options, parsed *stateOptions, args []string) int {
	if parsed.rgOnly != "" && (parsed.envOnly || parsed.sharedOnly) {
		opts.Log.Error("--rg cannot be combined with --env-only or --shared-only")
		return ExitUsage
	}
	if parsed.rgOnly != "" && parsed.auto {
		opts.Log.Error("--rg cannot be combined with --auto")
		return ExitUsage
	}
	if parsed.summary && parsed.rgOnly == "" {
		opts.Log.Error("--summary only applies to --rg")
		return ExitUsage
	}
	if parsed.rgOnly == "" {
		for _, arg := range args {
			if strings.HasPrefix(arg, "--rg") {
				opts.Log.Error("--rg needs a resource group name")
				return ExitUsage
			}
		}
	}
	return 0
}

func collectGroup(ctx context.Context, opts Options, rg string, overall *int) groupReport {
	result := opts.Az.Capture(ctx, az.AZ(
		"group", "show", "--name", rg, queryFlag, "properties.provisioningState", "-o", "tsv",
	), false)
	if result.ExitCode != 0 {
		return groupReport{state: "absent"}
	}
	state := strings.TrimSpace(result.Stdout)
	resources := opts.Az.Capture(ctx, az.AZ(
		"resource", "list", "--resource-group", rg,
		queryFlag, "sort_by(@, &name)[].{n:name, i:id}", "-o", "tsv",
	), false)
	report := groupReport{state: state}
	if resources.ExitCode == 0 {
		report.resources = collectResources(ctx, opts, resources.Stdout, overall)
	} else {
		*overall = 1
	}
	return report
}

func collectResources(ctx context.Context, opts Options, stdout string, overall *int) []resourceState {
	var out []resourceState
	for _, line := range strings.Split(stdout, "\n") {
		parts := strings.Split(line, "\t")
		if len(parts) < 2 {
			continue
		}
		name, id := parts[0], parts[1]
		if name == "" {
			continue
		}
		result := opts.Az.Capture(ctx, az.AZ(
			"resource", "show", "--ids", id,
			queryFlag, "properties.provisioningState || provisioningState", "-o", "tsv",
		), false)
		state := strings.TrimSpace(result.Stdout)
		if state == "" {
			state = "n/a"
		}
		if state == "None" || state == "null" {
			state = "n/a"
		}
		out = append(out, resourceState{name: name, state: state})
		if state != "Succeeded" && state != "n/a" {
			*overall = 1
		}
	}
	return out
}

func renderReport(opts Options, parsed *stateOptions, groups []string, collected map[string]groupReport) {
	opts.Log.Success("Information collection completed.")
	fmt.Fprintln(opts.Log.Data())
	opts.Log.Step("Report")
	opts.Log.Group("Report")
	if parsed.auto {
		renderAuto(opts, groups, collected)
	} else {
		renderExplicit(opts, parsed, collected)
	}
	opts.Log.EndGroup()
}

func renderAuto(opts Options, groups []string, collected map[string]groupReport) {
	opts.Log.LogVars("Subscription="+subscriptionName(opts), "Scope=auto-discovered")
	for _, rg := range groups {
		renderGroup(opts, rg, collected[rg], "")
	}
}

func renderExplicit(opts Options, parsed *stateOptions, collected map[string]groupReport) {
	opts.Log.LogVars("Subscription="+subscriptionName(opts), "Scope="+scopeLabel(parsed))
	if !parsed.sharedOnly {
		renderCollected(opts, opts.Config.RGName, collected, " (environment)")
	}
	if !parsed.envOnly {
		renderCollected(opts, opts.Config.SharedRGName, collected, " (shared)")
	}
}

func scopeLabel(parsed *stateOptions) string {
	switch {
	case parsed.envOnly && parsed.sharedOnly:
		return "environment + shared"
	case parsed.envOnly:
		return "environment only"
	case parsed.sharedOnly:
		return "shared only"
	default:
		return "environment + shared"
	}
}

func renderCollected(opts Options, rg string, collected map[string]groupReport, suffix string) {
	report, ok := collected[rg]
	if !ok {
		return
	}
	renderGroup(opts, rg, report, suffix)
}

func renderGroup(opts Options, rg string, report groupReport, suffix string) {
	opts.Log.Step("Resource group " + rg + suffix)
	width := nameWidth(report.resources)
	printStateLine(opts, provisioningState, report.state, width)
	opts.Log.Info("  Resources:")
	for _, resource := range report.resources {
		printStateLine(opts, resource.name, resource.state, width)
	}
}

func printStateLine(opts Options, name, state string, width int) {
	opts.Log.Info(fmt.Sprintf("  %-*s: %-12s  %s", width, name, state, statusToken(state)))
}

func statusToken(state string) string {
	if state == "absent" || state == "n/a" {
		return strings.Repeat(" ", 7)
	}
	label := "WARN:"
	switch state {
	case "Succeeded":
		label = "OK:"
	case "Failed", "Canceled":
		label = "ERROR:"
	}
	return fmt.Sprintf("%-6s ", label)
}

func nameWidth(resources []resourceState) int {
	width := len(provisioningState)
	for _, resource := range resources {
		if len(resource.name) > width {
			width = len(resource.name)
		}
	}
	return width
}

func subscriptionName(opts Options) string {
	if opts.Sub == nil {
		return "(unknown)"
	}
	return opts.Sub.SubscriptionName(context.Background(), opts.Config, false)
}

func dedupe(values []string) []string {
	seen := map[string]bool{}
	var out []string
	for _, value := range values {
		if !seen[value] {
			seen[value] = true
			out = append(out, value)
		}
	}
	return out
}
