package validate

import (
	"context"
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

// RunResources performs read-only probes of the deployed estate.
func RunResources(ctx context.Context, opts Options) int {
	if opts.HTTP == nil {
		opts.HTTP = DefaultHTTPClient()
	}
	opts.Log.InitCommandLog("validate-resources")
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))

	failures, skips := 0, 0

	groups := opts.Az.Capture(ctx, az.AZ(
		"group", "list", "--query",
		fmt.Sprintf("[?starts_with(name, 'rg-%s-')].name", opts.Config.BaseName),
		"-o", "tsv",
	), false)
	var groupNames []string
	for _, line := range strings.Split(groups.Stdout, "\n") {
		if name := strings.TrimSpace(line); name != "" {
			groupNames = append(groupNames, name)
		}
	}
	if len(groupNames) == 0 {
		opts.Log.Success("Provisioning state: no resource groups found (nothing deployed yet).")
	} else if opts.Checker != nil {
		for _, rg := range groupNames {
			switch code := opts.Checker.CheckGroup(ctx, rg, false); code {
			case 0:
				opts.Log.Info(resourceGroupLabel + rg + ": absent.")
				skips++
			case 2:
				opts.Log.Success(resourceGroupLabel + rg + ": all Succeeded.")
			default:
				opts.Log.Error(resourceGroupLabel + rg + ": not all Succeeded.")
				failures++
			}
		}
	}

	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		opts.Log.Warn("Could not read outputs: " + err.Error())
	}
	probeOpts := ProbeOptions{
		Az:            opts.Az,
		Log:           opts.Log,
		HTTP:          opts.HTTP,
		MaxAttempts:   envInt("PROBE_MAX_ATTEMPTS", 3),
		RetryDelay:    envDuration("PROBE_RETRY_DELAY", 0),
		Sleep:         time.Sleep,
		RGName:        opts.Config.RGName,
		SharedACRName: opts.Config.SharedACRName,
	}
	probes := []Probe{
		FunctionAppProbe{opts: probeOpts, app: outputs.GetString("functions.functionAppName")},
		FunctionAppProbe{opts: probeOpts, app: outputs.GetString("bff.functionAppName")},
		ContainerAppProbe{opts: probeOpts, app: outputs.GetString("containerapp.appName")},
		AcrProbe{opts: probeOpts},
		APIProbe{opts: probeOpts, fqdn: outputs.GetString("containerapp.fqdn")},
		BFFProbe{opts: probeOpts, fqdn: outputs.GetString("bff.functionAppFqdn")},
		WebProbe{opts: probeOpts, url: outputs.GetString("containerapp.webAppUrl")},
	}
	for _, probe := range probes {
		probeFailures, probeSkips := probe.Run(ctx)
		failures += probeFailures
		skips += probeSkips
	}
	for _, probe := range telemetryProbes(opts, outputs) {
		probeFailures, probeSkips := probe.Run(ctx)
		failures += probeFailures
		skips += probeSkips
	}

	opts.Log.Step("Summary")
	opts.Log.Info(fmt.Sprintf("Skipped (not yet provisioned): %d", skips))
	if failures == 0 {
		opts.Log.Success("All checks passed.")
		return 0
	}
	opts.Log.Error(fmt.Sprintf("%d check(s) FAILED.", failures))
	return 1
}

func envInt(name string, fallback int) int {
	value, err := strconv.Atoi(os.Getenv(name))
	if err != nil {
		return fallback
	}
	return value
}

func envDuration(name string, fallback time.Duration) time.Duration {
	value, err := strconv.ParseFloat(os.Getenv(name), 64)
	if err != nil {
		return fallback
	}
	return time.Duration(value * float64(time.Second))
}
