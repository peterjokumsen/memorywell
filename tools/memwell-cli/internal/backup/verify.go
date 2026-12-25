// Package backup verifies that data protection settings are present and
// recoverable. It only issues read-only Azure CLI queries.
package backup

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	flagName          = "--name"
	flagResourceGroup = "--resource-group"
	flagQuery         = "--query"
)

type Options struct {
	Config config.Config
	Log    *log.Logger
	Az     az.Runner
}

type cosmosBackupPolicy struct {
	Type                     string `json:"type"`
	ContinuousModeProperties *struct {
		Tier string `json:"tier"`
	} `json:"continuousModeProperties"`
	PeriodicModeProperties *struct {
		BackupIntervalInMinutes        int `json:"backupIntervalInMinutes"`
		BackupRetentionIntervalInHours int `json:"backupRetentionIntervalInHours"`
	} `json:"periodicModeProperties"`
}

type keyVaultProtection struct {
	SoftDelete      bool `json:"softDelete"`
	PurgeProtection bool `json:"purgeProtection"`
}

type postgresBackup struct {
	BackupRetentionDays int `json:"backupRetentionDays"`
}

type blobProtection struct {
	Versioning bool `json:"versioning"`
	Delete     *struct {
		Enabled bool `json:"enabled"`
		Days    int  `json:"days"`
	} `json:"delete"`
	ContainerDelete *struct {
		Enabled bool `json:"enabled"`
		Days    int  `json:"days"`
	} `json:"containerDelete"`
}

// RunVerify performs read-only checks of backup/retention/soft-delete settings.
func RunVerify(ctx context.Context, opts Options) int {
	opts.Log.InitCommandLog("backup-verify")
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))
	failures, skips := 0, 0
	check := func(fn func() (skip bool, fail bool)) {
		skip, fail := fn()
		if skip {
			skips++
		}
		if fail {
			failures++
		}
	}
	check(func() (bool, bool) { return verifyCosmos(ctx, opts) })
	check(func() (bool, bool) { return verifyKeyVault(ctx, opts) })
	check(func() (bool, bool) { return verifyPostgres(ctx, opts) })
	check(func() (bool, bool) { return verifyStorage(ctx, opts) })

	opts.Log.Step("Summary")
	opts.Log.Info(fmt.Sprintf("Skipped (not yet provisioned): %d", skips))
	if failures == 0 {
		opts.Log.Success("Backup verification passed.")
		return 0
	}
	opts.Log.Error(fmt.Sprintf("%d backup check(s) FAILED.", failures))
	return 1
}

func verifyCosmos(ctx context.Context, opts Options) (skip bool, fail bool) {
	resource := az.AZ("cosmosdb", "show", flagName, opts.Config.CosmosAccountName,
		flagResourceGroup, opts.Config.RGName)
	state := opts.Az.Capture(ctx, resource, false)
	if state.ExitCode != 0 {
		opts.Log.Info("Cosmos backup: skipped (account not provisioned yet).")
		return true, false
	}
	result := opts.Az.Capture(ctx, az.AZ("cosmosdb", "show", flagName, opts.Config.CosmosAccountName,
		flagResourceGroup, opts.Config.RGName, flagQuery, "backupPolicy", "-o", "json"), false)
	if result.ExitCode != 0 {
		opts.Log.Error("Cosmos backup: could not read backupPolicy.")
		return false, true
	}
	var policy cosmosBackupPolicy
	if err := json.Unmarshal([]byte(result.Stdout), &policy); err != nil {
		opts.Log.Error("Cosmos backup: could not parse backupPolicy.")
		return false, true
	}
	switch strings.ToLower(policy.Type) {
	case "continuous":
		tier := ""
		if policy.ContinuousModeProperties != nil {
			tier = policy.ContinuousModeProperties.Tier
		}
		if tier != "Continuous7Days" && tier != "Continuous30Days" {
			opts.Log.Error("Cosmos backup: continuous policy has unsupported or missing tier '" + tier + "'.")
			return false, true
		}
		opts.Log.Success("Cosmos backup: Continuous (" + tier + ").")
		return false, false
	case "periodic":
		if policy.PeriodicModeProperties == nil ||
			policy.PeriodicModeProperties.BackupRetentionIntervalInHours < 168 {
			opts.Log.Error("Cosmos backup: periodic retention must be at least 168 hours.")
			return false, true
		}
		opts.Log.Success(fmt.Sprintf("Cosmos backup: Periodic (%d hour retention).",
			policy.PeriodicModeProperties.BackupRetentionIntervalInHours))
		return false, false
	default:
		opts.Log.Error("Cosmos backup: missing or unknown backup policy type '" + policy.Type + "'.")
		return false, true
	}
}

func verifyKeyVault(ctx context.Context, opts Options) (skip bool, fail bool) {
	show := opts.Az.Capture(ctx, az.AZ("keyvault", "show", flagName, opts.Config.VaultName,
		flagResourceGroup, opts.Config.RGName, flagQuery,
		"{softDelete:properties.enableSoftDelete,purgeProtection:properties.enablePurgeProtection}",
		"-o", "json"), false)
	if show.ExitCode != 0 {
		opts.Log.Info("Key Vault protection: skipped (vault not provisioned yet).")
		return true, false
	}
	var protection keyVaultProtection
	if err := json.Unmarshal([]byte(show.Stdout), &protection); err != nil {
		opts.Log.Error("Key Vault protection: could not parse protection settings.")
		return false, true
	}
	if !protection.SoftDelete {
		opts.Log.Error("Key Vault protection: soft delete is disabled.")
		return false, true
	}
	if opts.Config.Environment == "prod" && !protection.PurgeProtection {
		opts.Log.Error("Key Vault protection: purge protection must be enabled in prod.")
		return false, true
	}
	opts.Log.Success(fmt.Sprintf("Key Vault protection: soft delete enabled, purge protection=%t.", protection.PurgeProtection))
	return false, false
}

func verifyPostgres(ctx context.Context, opts Options) (skip bool, fail bool) {
	if !opts.Config.EnablePostgres {
		opts.Log.Info("PostgreSQL backup: skipped (ENABLE_POSTGRES=false).")
		return true, false
	}
	show := opts.Az.Capture(ctx, az.AZ("postgres", "flexible-server", "show",
		flagName, opts.Config.PostgresServerName(), flagResourceGroup, opts.Config.RGName), false)
	if show.ExitCode != 0 {
		opts.Log.Info("PostgreSQL backup: skipped (server not provisioned yet).")
		return true, false
	}
	result := opts.Az.Capture(ctx, az.AZ("postgres", "flexible-server", "show",
		flagName, opts.Config.PostgresServerName(), flagResourceGroup, opts.Config.RGName,
		flagQuery, "backup", "-o", "json"), false)
	if result.ExitCode != 0 {
		opts.Log.Error("PostgreSQL backup: could not read backup configuration.")
		return false, true
	}
	var backup postgresBackup
	if err := json.Unmarshal([]byte(result.Stdout), &backup); err != nil {
		opts.Log.Error("PostgreSQL backup: could not parse backup configuration.")
		return false, true
	}
	if backup.BackupRetentionDays < 7 {
		opts.Log.Error(fmt.Sprintf("PostgreSQL backup: retention %d day(s) is below the 7-day minimum.", backup.BackupRetentionDays))
		return false, true
	}
	opts.Log.Success(fmt.Sprintf("PostgreSQL backup: %d day retention.", backup.BackupRetentionDays))
	return false, false
}

func verifyStorage(ctx context.Context, opts Options) (skip bool, fail bool) {
	outputs, err := config.LoadOutputsFor(opts.Config.OutputsPath(), opts.Config)
	if err != nil {
		opts.Log.Error("Storage protection: could not read provisioning outputs.")
		return false, true
	}
	account := outputs.GetString("foundation.storageAccountName")
	if account == "" {
		opts.Log.Info("Storage protection: skipped (storage account not in provisioning outputs).")
		return true, false
	}
	result := opts.Az.Capture(ctx, az.AZ("storage", "account", "blob-service-properties", "show",
		"--account-name", account, flagResourceGroup, opts.Config.RGName,
		flagQuery, "{versioning:isVersioningEnabled,delete:deleteRetentionPolicy,containerDelete:containerDeleteRetentionPolicy}",
		"-o", "json"), false)
	if result.ExitCode != 0 {
		opts.Log.Error("Storage protection: could not read blob service properties.")
		return false, true
	}
	var protection blobProtection
	if err := json.Unmarshal([]byte(result.Stdout), &protection); err != nil {
		opts.Log.Error("Storage protection: could not parse blob service properties.")
		return false, true
	}
	if !protection.Versioning {
		opts.Log.Error("Storage protection: blob versioning is disabled.")
		return false, true
	}
	if protection.Delete == nil || !protection.Delete.Enabled || protection.Delete.Days < 1 {
		opts.Log.Error("Storage protection: blob soft delete is disabled.")
		return false, true
	}
	if protection.ContainerDelete == nil || !protection.ContainerDelete.Enabled || protection.ContainerDelete.Days < 1 {
		opts.Log.Error("Storage protection: container soft delete is disabled.")
		return false, true
	}
	opts.Log.Success(fmt.Sprintf("Storage protection: versioning + soft delete (%d days blobs/%d days containers).",
		protection.Delete.Days, protection.ContainerDelete.Days))
	return false, false
}
