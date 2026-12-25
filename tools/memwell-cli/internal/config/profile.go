package config

import (
	"fmt"
	"strings"
)

const (
	EnvironmentDev     = "dev"
	EnvironmentStaging = "staging"
	EnvironmentProd    = "prod"
	// EnvironmentTest is a legacy environment retained for existing
	// deployments. It keeps persistent/family classification and production-like
	// private networking; it is not a disposable development profile.
	EnvironmentTest = "test"

	LifecycleDisposable = "disposable"
	LifecycleProtected  = "protected"
	LifecyclePersistent = "persistent"

	DataClassSynthetic = "synthetic"
	DataClassFamily    = "family"

	// EnableDevSyntheticUsersEnv is the explicit server-side opt-in consumed by
	// #393. It is valid only for the dev profile and defaults off everywhere.
	EnableDevSyntheticUsersEnv = "ENABLE_DEV_SYNTHETIC_USERS"
)

// Profile is the centrally resolved deployment profile contract. Bicep mirrors
// these values in infra/_types.bicep; keep the two definitions aligned.
type Profile struct {
	Name                       string
	NetworkEnabled             bool
	PrivateNetworkingRequired  bool
	DisableCosmosPublicNetwork bool
	Lifecycle                  string
	DataClass                  string
	Disposable                 bool
	Synthetic                  bool
	Legacy                     bool
	MonitoringRetentionDays    int
	SoftDeleteRetentionDays    int
	DerivedCoolAfterDays       int
	DerivedColdAfterDays       int
	TempUploadsRetentionDays   int
}

// ProfileFor resolves a validated deployment profile. An empty environment
// selects the default dev profile for backwards-compatible Config literals.
func ProfileFor(environment string) (Profile, error) {
	normalized := strings.TrimSpace(environment)
	switch {
	case normalized == "" || normalized == EnvironmentDev || (strings.HasPrefix(normalized, "dev-") && len(normalized) > len("dev-")):
		return Profile{
			Name:                       EnvironmentDev,
			NetworkEnabled:             false,
			PrivateNetworkingRequired:  false,
			DisableCosmosPublicNetwork: false,
			Lifecycle:                  LifecycleDisposable,
			DataClass:                  DataClassSynthetic,
			Disposable:                 true,
			Synthetic:                  true,
			MonitoringRetentionDays:    30,
			SoftDeleteRetentionDays:    30,
			DerivedCoolAfterDays:       7,
			DerivedColdAfterDays:       30,
			TempUploadsRetentionDays:   1,
		}, nil
	case normalized == EnvironmentStaging:
		return Profile{
			Name:                       EnvironmentStaging,
			NetworkEnabled:             true,
			PrivateNetworkingRequired:  true,
			DisableCosmosPublicNetwork: true,
			Lifecycle:                  LifecycleProtected,
			DataClass:                  DataClassSynthetic,
			Disposable:                 false,
			Synthetic:                  true,
			MonitoringRetentionDays:    30,
			SoftDeleteRetentionDays:    30,
			DerivedCoolAfterDays:       30,
			DerivedColdAfterDays:       180,
			TempUploadsRetentionDays:   7,
		}, nil
	case normalized == EnvironmentTest:
		return Profile{
			Name:                       EnvironmentTest,
			NetworkEnabled:             true,
			PrivateNetworkingRequired:  true,
			DisableCosmosPublicNetwork: true,
			Lifecycle:                  LifecyclePersistent,
			DataClass:                  DataClassFamily,
			Legacy:                     true,
			MonitoringRetentionDays:    90,
			SoftDeleteRetentionDays:    30,
			DerivedCoolAfterDays:       30,
			DerivedColdAfterDays:       180,
			TempUploadsRetentionDays:   7,
		}, nil
	case normalized == EnvironmentProd:
		return Profile{
			Name:                       EnvironmentProd,
			NetworkEnabled:             true,
			PrivateNetworkingRequired:  true,
			DisableCosmosPublicNetwork: true,
			Lifecycle:                  LifecyclePersistent,
			DataClass:                  DataClassFamily,
			MonitoringRetentionDays:    90,
			SoftDeleteRetentionDays:    30,
			DerivedCoolAfterDays:       30,
			DerivedColdAfterDays:       180,
			TempUploadsRetentionDays:   7,
		}, nil
	default:
		return Profile{}, fmt.Errorf("invalid ENVIRONMENT %q (expected dev, staging, prod or legacy test)", environment)
	}
}

// Profile resolves this configuration's profile. Call ValidateProfile first
// for mutating operations so an unsupported environment fails closed.
func (c Config) Profile() Profile {
	profile, err := ProfileFor(c.Environment)
	if err != nil {
		return Profile{Name: c.Environment}
	}
	return profile
}

// ValidateProfile rejects unsupported environments before any mutation.
func (c Config) ValidateProfile() error {
	_, err := ProfileFor(c.Environment)
	return err
}

// NetworkEnabled reports whether this profile owns VNet/subnet/private DNS
// resources.
func (c Config) NetworkEnabled() bool { return c.Profile().NetworkEnabled }

// PrivateNetworkingRequired reports whether private endpoints and private DNS
// are mandatory and failure to provide them must not fall back to public
// network access.
func (c Config) PrivateNetworkingRequired() bool { return c.Profile().PrivateNetworkingRequired }

// IsDisposable reports whether teardown automation may treat the environment as
// disposable without an explicit staging approval allowlist.
func (c Config) IsDisposable() bool { return c.Profile().Disposable }

// ClassificationTags returns the resource-group/resource classification tags.
func (c Config) ClassificationTags() map[string]string {
	profile := c.Profile()
	return map[string]string{
		"Environment": c.Environment,
		"BaseName":    c.BaseName,
		"Lifecycle":   profile.Lifecycle,
		"DataClass":   profile.DataClass,
	}
}

// SWAName is the environment-scoped Static Web App name.
func (c Config) SWAName() string {
	return fmt.Sprintf("web-%s-%s", c.BaseName, c.Environment)
}

// LegacySWAName is the pre-profile Static Web App name. It is only used as a
// compatibility lookup for existing dev/prod deployments.
func (c Config) LegacySWAName() string {
	return "web-" + c.BaseName
}

// DevSyntheticUsersEnabled resolves the #393 capability contract. It is true
// only when the dev profile is selected, the environment is classified
// disposable/synthetic, and the explicit opt-in is set.
func (c Config) DevSyntheticUsersEnabled() bool {
	profile := c.Profile()
	return profile.Name == EnvironmentDev && profile.Disposable && profile.Synthetic && c.EnableDevSyntheticUsers
}

// ValidateDevSyntheticUsers fails closed if the dev-only opt-in is requested
// for any non-dev/legacy/staging/prod or unsupported profile.
func (c Config) ValidateDevSyntheticUsers() error {
	if !c.EnableDevSyntheticUsers {
		return nil
	}
	profile := c.Profile()
	if profile.Name != EnvironmentDev || !profile.Disposable || !profile.Synthetic {
		return fmt.Errorf("%s=true is allowed only for the dev disposable/synthetic profile (environment %q)", EnableDevSyntheticUsersEnv, c.Environment)
	}
	return nil
}
