// Package teardown deletes MemoryWell resource groups and optionally purges
// the soft-deleted Key Vault.
package teardown

import (
	"context"
	"fmt"
	"os"
	"strconv"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	flagName      = "--name"
	keyVaultLabel = "Key Vault "
)

// Options are the dependencies for one teardown run.
type Options struct {
	Config      config.Config
	Log         *log.Logger
	Az          az.Runner
	Sub         *deploy.Deployment
	PurgeVault  bool
	Shared      bool
	Sleep       func(time.Duration)
	WaitMinutes int
}

// Run tears down the environment resource group, optionally purging the
// vault and deleting the shared resource group.
func Run(ctx context.Context, opts Options) int {
	opts.prepare()
	cfg := opts.Config
	opts.Log.InitCommandLog("teardown")
	opts.Log.LogVars(
		"Subscription="+cfg.SubscriptionID,
		"Resource group="+cfg.RGName,
		"KeyVault="+cfg.VaultName,
		fmt.Sprintf("PurgeVault=%t", opts.PurgeVault),
		fmt.Sprintf("DeleteShared=%t", opts.Shared),
	)
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", cfg.SubscriptionID))
	opts.Log.Step("Groups in subscription:")
	opts.Az.Run(ctx, az.AZ("group", "list", "--query", "[].name", "-o", "tsv"))

	envExisted, code := deleteEnvironmentGroup(ctx, &opts)
	if code != 0 {
		return code
	}
	if opts.PurgeVault {
		opts.purgeRequestedVault(ctx, envExisted)
	}
	if opts.Shared {
		deleteShared(ctx, opts)
	} else {
		opts.Log.Info("Shared resource group " + cfg.SharedRGName + " kept (pass --shared to delete it too).")
	}
	return 0
}

func (o *Options) prepare() {
	if o.Sleep == nil {
		o.Sleep = time.Sleep
	}
	if o.WaitMinutes > 0 {
		return
	}
	o.WaitMinutes = 10
	if raw := os.Getenv("VAULT_PURGE_WAIT_MINUTES"); raw != "" {
		if minutes, err := strconv.Atoi(raw); err == nil {
			o.WaitMinutes = minutes
		}
	}
}

func deleteEnvironmentGroup(ctx context.Context, opts *Options) (bool, int) {
	opts.Log.Step("Deleting resource group " + opts.Config.RGName + "...")
	exists, err := opts.Sub.GroupExists(ctx, opts.Config.RGName)
	if err != nil {
		return false, 1
	}
	if exists != "true" {
		opts.Log.Info("Resource group " + opts.Config.RGName + " not found; skipping delete.")
		return false, 0
	}
	opts.Az.Run(ctx, az.AZ("group", "delete", flagName, opts.Config.RGName, "--yes", "--no-wait"))
	return true, 0
}

func (o *Options) purgeRequestedVault(ctx context.Context, envExisted bool) {
	vaultWasLive := false
	live := o.Az.Capture(ctx, az.AZ("keyvault", "show", flagName, o.Config.VaultName), false)
	if live.ExitCode == 0 {
		vaultWasLive = true
		o.Log.Info(keyVaultLabel + o.Config.VaultName + " live; waiting for soft-deleted.")
	} else {
		o.Log.Info(keyVaultLabel + o.Config.VaultName + " not live before delete.")
	}
	purgeVault(ctx, *o, envExisted, vaultWasLive)
}

func purgeVault(ctx context.Context, opts Options, envExisted, vaultWasLive bool) {
	vault := opts.Config.VaultName
	switch {
	case envExisted && vaultWasLive:
		if !waitForSoftDeleted(ctx, opts) {
			return
		}
		opts.Log.Step("Purging soft-deleted Key Vault " + vault + "...")
		opts.Az.Run(ctx, az.AZ("keyvault", "purge", flagName, vault))
		opts.Log.Success("Environment resource group deleted, vault purged.")
	case opts.Sub.VaultIsSoftDeleted(ctx, vault):
		opts.Log.Step("Purging soft-deleted Key Vault " + vault + "...")
		opts.Az.Run(ctx, az.AZ("keyvault", "purge", flagName, vault))
		opts.Log.Success(keyVaultLabel + vault + " purged.")
	default:
		opts.Log.Success(keyVaultLabel + vault + " is neither live nor soft-deleted; nothing to purge.")
	}
}

func waitForSoftDeleted(ctx context.Context, opts Options) bool {
	maxAttempts := opts.WaitMinutes * 60 / 10
	vault := opts.Config.VaultName
	opts.Log.Step(fmt.Sprintf("Waiting for soft-deleted Key Vault %s (up to ~%d min)...", vault, opts.WaitMinutes))
	opts.Log.Group("Waiting for " + vault + " to become soft-deleted")
	for attempt := 1; !opts.Sub.VaultIsSoftDeleted(ctx, vault); attempt++ {
		if attempt >= maxAttempts {
			opts.Log.EndGroup()
			opts.Log.Error("Vault " + vault + " not soft-deleted in time; purge skipped.")
			return false
		}
		opts.Log.Warn(fmt.Sprintf("Attempt %d/%d: not soft-deleted yet, retrying in 10s...", attempt, maxAttempts))
		opts.Sleep(10 * time.Second)
	}
	opts.Log.EndGroup()
	return true
}

func deleteShared(ctx context.Context, opts Options) {
	opts.Log.Step("Deleting shared resource group " + opts.Config.SharedRGName + "...")
	exists, err := opts.Sub.GroupExists(ctx, opts.Config.SharedRGName)
	if err != nil {
		opts.Log.Error("Could not delete the shared resource group.")
		return
	}
	if exists == "true" {
		opts.Az.Run(ctx, az.AZ("group", "delete", flagName, opts.Config.SharedRGName, "--yes", "--no-wait"))
	} else {
		opts.Log.Info("Shared resource group " + opts.Config.SharedRGName + " not found; skipping delete.")
	}
	opts.Log.Success("Teardown complete (environment and shared resource groups deleting).")
}
