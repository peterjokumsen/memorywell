// Package owner manages the explicit, operator-authorized initial-owner
// bootstrap record stored in Cosmos DB and provides safe status/repair checks.
package owner

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/ids"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	// ContainerInstance holds the singleton operator-managed instance records.
	ContainerInstance = "instance"
	// OwnerDocumentID is the singleton initial-owner bootstrap record id.
	OwnerDocumentID = "owner"
	// ContainerHouseholds stores household documents.
	ContainerHouseholds = "households"
	// ContainerContributors stores household contributor memberships.
	ContainerContributors = "contributors"
	// StatusPending means the bootstrap record is installed but not consumed.
	StatusPending = "pending"
	// StatusInitializing is the temporary claim state used by the BFF and CLI.
	StatusInitializing = "initializing"
	// StatusClaimed means the initial-owner bootstrap was consumed.
	StatusClaimed = "claimed"
	// RoleOwner is the display name stored for owner memberships.
	RoleOwner = "Owner"
	// ExitUsage is returned for invalid command usage.
	ExitUsage = 2
	// DefaultStaleAfter is the default age after which an in-flight
	// initialization may be treated as interrupted and safely reconciled.
	DefaultStaleAfter = 2 * time.Minute

	claimModeSetup                 = "setup"
	claimModeRepair                = "repair"
	inspectOwnerStateErrorPrefix   = "Could not inspect owner state: "
	alreadyPendingPrefix           = "Owner bootstrap is already pending for "
	idempotentSuffix               = " (idempotent)."
	activeInitializationMessage    = "owner initialization appears active; wait until it is stale or inspect the running provisioner"
	interruptedInitializationLabel = "interrupted/stale"
	inconsistentOwnerStateReason   = "owner bootstrap record and household data are inconsistent"
)

var (
	// ErrConflict indicates a conditional or create-only write lost a race.
	ErrConflict = errors.New("owner record conflict")
	// ErrNotFound indicates an item does not exist.
	ErrNotFound         = errors.New("not found")
	errAmbiguousOutcome = errors.New("ambiguous persistence outcome")
)

// Record is the operator-managed initial-owner bootstrap document.
type Record struct {
	ID               string `json:"id"`
	IdentityProvider string `json:"identityProvider"`
	UserID           string `json:"userId"`
	Status           string `json:"status"`
	HouseholdID      string `json:"householdId,omitempty"`
	ContributorID    string `json:"contributorId,omitempty"`
	SchemaVersion    int    `json:"schemaVersion,omitempty"`
	CreatedAt        string `json:"createdAt,omitempty"`
	ClaimedAt        string `json:"claimedAt,omitempty"`
	UpdatedAt        string `json:"updatedAt,omitempty"`
	ClaimToken       string `json:"claimToken,omitempty"`
	ClaimStartedAt   string `json:"claimStartedAt,omitempty"`
	ClaimMode        string `json:"claimMode,omitempty"`
}

func (r Record) clone() Record { return r }

// Household is the subset of household state needed for owner verification.
type Household struct {
	ID   string
	Name string
}

// Store is the versioned persistence surface used by the owner command.
type Store interface {
	GetOwnerVersioned(context.Context) (*OwnerVersion, error)
	CreateOwner(context.Context, Record) (string, error)
	ReplaceOwner(context.Context, Record, string) (string, error)
	DeleteOwner(context.Context, string) (bool, error)
	ListHouseholds(context.Context) ([]Household, error)
	ListContributors(context.Context, string) ([]map[string]any, error)
	GetContributorVersioned(context.Context, string, string) (*StoredDocument, error)
	CreateContributor(context.Context, string, map[string]any) (string, error)
	ReplaceContributor(context.Context, string, map[string]any, string) (string, error)
	DeleteContributor(context.Context, string, string, string) (bool, error)
}

// Options are the dependencies and flags for one owner command invocation.
type Options struct {
	Command          string
	Log              *log.Logger
	Out              io.Writer
	Store            Store
	IdentityProvider string
	UserID           string
	HouseholdID      string
	Replace          bool
	Yes              bool
	JSON             bool
	StaleAfter       time.Duration
	Now              func() time.Time
}

// StatusReport is the machine-readable owner status summary.
type StatusReport struct {
	Status                 string `json:"status"`
	OwnerStatus            string `json:"ownerStatus,omitempty"`
	IdentityProvider       string `json:"identityProvider,omitempty"`
	UserID                 string `json:"userId,omitempty"`
	HouseholdCount         int    `json:"householdCount"`
	HouseholdID            string `json:"householdId,omitempty"`
	ActiveOwnerMemberships int    `json:"activeOwnerMemberships"`
	CanInitializeHousehold bool   `json:"canInitializeHousehold"`
	NeedsRepair            bool   `json:"needsRepair"`
	Reason                 string `json:"reason,omitempty"`
	ClaimMode              string `json:"claimMode,omitempty"`
	ClaimStartedAt         string `json:"claimStartedAt,omitempty"`
	InitializationActive   bool   `json:"initializationActive,omitempty"`
}

type identity struct {
	Provider string
	UserID   string
}

// Run dispatches owner subcommands and returns the process exit code.
func Run(ctx context.Context, opts Options) int {
	if opts.Now == nil {
		opts.Now = time.Now
	}
	if opts.StaleAfter <= 0 {
		opts.StaleAfter = DefaultStaleAfter
	}
	if opts.Log == nil {
		opts.Log = log.New(log.Options{Out: opts.Out, Data: io.Discard, Format: log.FormatLocal})
	}
	if opts.Out == nil {
		opts.Out = io.Discard
	}
	if opts.Store == nil {
		opts.Log.Error("Cosmos owner store is not configured.")
		return 1
	}
	switch opts.Command {
	case "bootstrap":
		return runBootstrap(ctx, opts)
	case "status":
		return runStatus(ctx, opts)
	case "repair":
		return runRepair(ctx, opts)
	default:
		opts.Log.Error("Unknown owner command: " + opts.Command + " (expected bootstrap, status or repair)")
		return ExitUsage
	}
}

func parseIdentity(provider, userID string) (identity, error) {
	normalizedProvider := strings.ToLower(strings.TrimSpace(provider))
	trimmedUserID := strings.TrimSpace(userID)
	if normalizedProvider == "" || trimmedUserID == "" {
		return identity{}, errors.New("--identity-provider and --user-id are required")
	}
	if strings.ContainsAny(normalizedProvider, " \t\r\n") || strings.ContainsAny(trimmedUserID, "\r\n") {
		return identity{}, errors.New("identity provider and user id must not contain whitespace or line breaks")
	}
	return identity{Provider: normalizedProvider, UserID: trimmedUserID}, nil
}

func identityMatches(provider, userID, otherProvider, otherUserID string) bool {
	if userID == "" || otherUserID == "" || userID != otherUserID {
		return false
	}
	if otherProvider == "" {
		return true
	}
	return strings.EqualFold(provider, otherProvider)
}

func recordMatches(record *Record, want identity) bool {
	return record != nil && identityMatches(want.Provider, want.UserID, record.IdentityProvider, record.UserID)
}

func dryRun(opts Options) bool {
	return opts.Log != nil && opts.Log.DryRun()
}

func timestamp(opts Options) string {
	return opts.Now().UTC().Format("2006-01-02T15:04:05.000000Z")
}

func newClaimToken() string {
	var buffer [16]byte
	if _, err := rand.Read(buffer[:]); err != nil {
		return fmt.Sprintf("claim-%d", time.Now().UnixNano())
	}
	return hex.EncodeToString(buffer[:])
}

func runBootstrap(ctx context.Context, opts Options) int {
	id, err := parseIdentity(opts.IdentityProvider, opts.UserID)
	if err != nil {
		opts.Log.Error(err.Error())
		return ExitUsage
	}
	state, err := loadState(ctx, opts.Store, "")
	if err != nil {
		opts.Log.Error(inspectOwnerStateErrorPrefix + err.Error())
		return 1
	}
	if state.owner != nil {
		return handleExistingBootstrap(ctx, opts, state, id)
	}
	if len(state.households) > 0 {
		opts.Log.Error(fmt.Sprintf(
			"Household data already exists (%d household(s)); refusing to install an initial-owner bootstrap. "+
				"Use `memwell owner repair --identity-provider %s --user-id %s --household <id> --yes` after inspecting `memwell owner status`.",
			len(state.households), id.Provider, id.UserID))
		return 1
	}
	record := Record{
		ID:               OwnerDocumentID,
		IdentityProvider: id.Provider,
		UserID:           id.UserID,
		Status:           StatusPending,
		SchemaVersion:    1,
		CreatedAt:        timestamp(opts),
		UpdatedAt:        timestamp(opts),
	}
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would create initial-owner bootstrap for %s/%s (status pending).\n", id.Provider, id.UserID)
		return 0
	}
	if _, err := opts.Store.CreateOwner(ctx, record); err != nil {
		if !errors.Is(err, ErrConflict) {
			opts.Log.Error("Could not create owner bootstrap: " + err.Error())
			return 1
		}
		refreshed, loadErr := loadState(ctx, opts.Store, "")
		if loadErr != nil {
			opts.Log.Error("Owner bootstrap conflicted and state could not be reloaded: " + loadErr.Error())
			return 1
		}
		if refreshed.owner != nil && recordMatches(refreshed.owner, id) && refreshed.owner.Status == StatusPending && len(refreshed.households) == 0 {
			opts.Log.Success(alreadyPendingPrefix + id.Provider + "/" + id.UserID + idempotentSuffix)
			return 0
		}
		opts.Log.Error("Owner bootstrap conflicted with an existing or concurrent record. Run `memwell owner status` before retrying.")
		return 1
	}
	opts.Log.Success("Initial-owner bootstrap configured for " + id.Provider + "/" + id.UserID + ".")
	opts.Log.Info("Next: sign in with that identity and complete initial household setup; use `memwell owner status` to verify recorded state.")
	return 0
}

func handleExistingBootstrap(ctx context.Context, opts Options, state ownerState, id identity) int {
	record := state.owner
	if !recordMatches(record, id) {
		opts.Log.Error("An owner bootstrap already exists for a different identity; refusing to overwrite it. " +
			"Use `memwell owner status` to inspect state and `memwell owner repair --replace ... --yes` for an explicit guarded change.")
		return 1
	}
	if record.Status == StatusPending && len(state.households) == 0 {
		opts.Log.Success(alreadyPendingPrefix + id.Provider + "/" + id.UserID + idempotentSuffix)
		return 0
	}
	if record.Status == StatusClaimed && len(state.households) > 0 {
		report, _ := buildStatusReport(ctx, state, opts)
		if report.Status == "initialized" {
			opts.Log.Success("Owner bootstrap is already initialized for household " + report.HouseholdID + idempotentSuffix)
			return 0
		}
		opts.Log.Error("Owner bootstrap is consumed but owner state needs repair: " + report.Reason)
		opts.Log.Info("Inspect `memwell owner status` and run the documented guarded repair procedure.")
		return 1
	}
	if record.Status == StatusInitializing {
		opts.Log.Error("Owner initialization is in progress or interrupted. Inspect `memwell owner status` and use guarded repair reconciliation.")
		return 1
	}
	opts.Log.Error("Owner bootstrap state requires repair before rerunning bootstrap; run `memwell owner status`.")
	return 1
}

func runStatus(ctx context.Context, opts Options) int {
	state, err := loadState(ctx, opts.Store, opts.HouseholdID)
	if err != nil {
		opts.Log.Error(inspectOwnerStateErrorPrefix + err.Error())
		return 1
	}
	report, err := buildStatusReport(ctx, state, opts)
	if err != nil {
		opts.Log.Error("Could not inspect contributor memberships: " + err.Error())
		return 1
	}
	if opts.JSON {
		encoded, err := json.MarshalIndent(report, "", "  ")
		if err != nil {
			opts.Log.Error("Could not encode owner status: " + err.Error())
			return 1
		}
		fmt.Fprintln(opts.Out, string(encoded))
	} else {
		printStatus(opts.Out, report)
	}
	if report.Status == "initialized" {
		return 0
	}
	opts.Log.Warn("Owner state is " + report.Status + "; authenticated-owner readiness is not verified until the owner signs in.")
	return 1
}

func printStatus(out io.Writer, report StatusReport) {
	fmt.Fprintf(out, "Owner state: %s\n", report.Status)
	if report.OwnerStatus != "" {
		fmt.Fprintf(out, "Bootstrap record: %s\n", report.OwnerStatus)
	}
	if report.UserID != "" {
		fmt.Fprintf(out, "Identity: %s/%s\n", report.IdentityProvider, report.UserID)
	}
	fmt.Fprintf(out, "Households: %d\n", report.HouseholdCount)
	if report.HouseholdID != "" {
		fmt.Fprintf(out, "Owner household: %s\n", report.HouseholdID)
	}
	fmt.Fprintf(out, "Active owner memberships: %d\n", report.ActiveOwnerMemberships)
	fmt.Fprintf(out, "Can initialize household: %t\n", report.CanInitializeHousehold)
	if report.ClaimMode != "" {
		fmt.Fprintf(out, "Initialization mode: %s\n", report.ClaimMode)
	}
	if report.ClaimStartedAt != "" {
		fmt.Fprintf(out, "Initialization started: %s (active: %t)\n", report.ClaimStartedAt, report.InitializationActive)
	}
	if report.Reason != "" {
		fmt.Fprintf(out, "Reason: %s\n", report.Reason)
	}
}

type ownerState struct {
	owner        *Record
	ownerVersion string
	households   []Household
	contributors map[string][]map[string]any
}

func loadState(ctx context.Context, store Store, householdID string) (ownerState, error) {
	ownerVersion, err := store.GetOwnerVersioned(ctx)
	if err != nil {
		return ownerState{}, err
	}
	households, err := store.ListHouseholds(ctx)
	if err != nil {
		return ownerState{}, err
	}
	state := ownerState{
		households:   households,
		contributors: map[string][]map[string]any{},
	}
	if ownerVersion != nil {
		record := ownerVersion.Record.clone()
		state.owner = &record
		state.ownerVersion = ownerVersion.Version
	}
	targets := make([]string, 0, len(households))
	if householdID != "" {
		if !hasHousehold(households, householdID) {
			return ownerState{}, fmt.Errorf("household %q was not found", householdID)
		}
		targets = append(targets, householdID)
	} else {
		for _, household := range households {
			targets = append(targets, household.ID)
		}
	}
	for _, id := range targets {
		contributors, err := store.ListContributors(ctx, id)
		if err != nil {
			return ownerState{}, fmt.Errorf("list contributors for household %s: %w", id, err)
		}
		state.contributors[id] = contributors
	}
	return state, nil
}

func hasHousehold(households []Household, id string) bool {
	for _, household := range households {
		if household.ID == id {
			return true
		}
	}
	return false
}

func buildStatusReport(ctx context.Context, state ownerState, opts Options) (StatusReport, error) {
	report := StatusReport{
		HouseholdCount: len(state.households),
		OwnerStatus:    "absent",
		Status:         "unconfigured",
	}
	fillOwnerStatus(&report, state, opts)
	contributors, err := loadOwnerContributors(ctx, state, opts)
	if err != nil {
		return report, err
	}
	matchingOwners := countOwnerMemberships(&report, state, contributors)
	classifyStatus(&report, state, matchingOwners, opts)
	return report, nil
}

func fillOwnerStatus(report *StatusReport, state ownerState, opts Options) {
	if state.owner == nil {
		return
	}
	report.OwnerStatus = state.owner.Status
	report.IdentityProvider = state.owner.IdentityProvider
	report.UserID = state.owner.UserID
	report.HouseholdID = state.owner.HouseholdID
	report.ClaimMode = state.owner.ClaimMode
	report.ClaimStartedAt = state.owner.ClaimStartedAt
	report.CanInitializeHousehold = state.owner.Status == StatusPending && len(state.households) == 0
	if state.owner.Status != StatusInitializing {
		return
	}
	active, _, known := initializationActivity(opts, state.owner)
	report.InitializationActive = known && active
}

func loadOwnerContributors(
	ctx context.Context,
	state ownerState,
	opts Options,
) (map[string][]map[string]any, error) {
	if state.owner == nil ||
		state.owner.HouseholdID == "" ||
		state.contributors[state.owner.HouseholdID] != nil {
		return state.contributors, nil
	}
	loaded, err := opts.Store.ListContributors(ctx, state.owner.HouseholdID)
	if err != nil {
		return nil, err
	}
	return map[string][]map[string]any{state.owner.HouseholdID: loaded}, nil
}

func countOwnerMemberships(
	report *StatusReport,
	state ownerState,
	contributors map[string][]map[string]any,
) int {
	matchingOwners := 0
	for householdID, docs := range contributors {
		for _, doc := range docs {
			if !isActiveOwner(doc) {
				continue
			}
			report.ActiveOwnerMemberships++
			if matchesOwnerHousehold(state, householdID, doc) {
				matchingOwners++
			}
		}
	}
	return matchingOwners
}

func isActiveOwner(doc map[string]any) bool {
	return isActiveContributor(doc) && isOwnerRole(doc)
}

func matchesOwnerHousehold(state ownerState, householdID string, doc map[string]any) bool {
	return state.owner != nil &&
		state.owner.HouseholdID == householdID &&
		contributorMatchesIdentity(doc, state.owner.IdentityProvider, state.owner.UserID)
}

func classifyStatus(report *StatusReport, state ownerState, matchingOwners int, opts Options) {
	status, reason := resolveOwnerStatus(state, matchingOwners, report.ActiveOwnerMemberships, opts)
	report.Status = status
	report.Reason = reason
	report.NeedsRepair = status == "pending" || status == "needs_repair"
}

func resolveOwnerStatus(
	state ownerState,
	matchingOwners, activeOwners int,
	opts Options,
) (string, string) {
	if state.owner == nil {
		if len(state.households) == 0 {
			return "unconfigured", "no owner bootstrap record and no households"
		}
		return "needs_repair", inconsistentOwnerStateReason
	}
	switch state.owner.Status {
	case StatusPending:
		if len(state.households) == 0 {
			return "pending", "owner bootstrap is installed but has not been consumed"
		}
		return "needs_repair", inconsistentOwnerStateReason
	case StatusClaimed:
		return resolveClaimedStatus(state, matchingOwners, activeOwners)
	case StatusInitializing:
		return resolveInitializingStatus(opts, state.owner)
	default:
		return "needs_repair", inconsistentOwnerStateReason
	}
}

func resolveClaimedStatus(state ownerState, matchingOwners, activeOwners int) (string, string) {
	if len(state.households) == 0 {
		return "needs_repair", "owner bootstrap is claimed but no household exists"
	}
	if state.owner.HouseholdID == "" {
		return "needs_repair", "claimed bootstrap is missing its household link"
	}
	if !hasHousehold(state.households, state.owner.HouseholdID) {
		return "needs_repair", "claimed bootstrap household does not exist"
	}
	if matchingOwners != 1 {
		return "needs_repair", "owner household does not have exactly one matching active Owner membership"
	}
	if activeOwners != 1 {
		return "needs_repair", "owner household has additional active Owner memberships"
	}
	return "initialized", ""
}

func resolveInitializingStatus(opts Options, record *Record) (string, string) {
	active, detail, known := initializationActivity(opts, record)
	if !known {
		return "needs_repair", detail + "; provide --replace --yes to reconcile after confirming interruption"
	}
	if active {
		return "needs_repair", detail + "; wait for completion or reconcile after it is stale"
	}
	return "needs_repair", detail + "; run guarded `owner repair --yes` to reconcile"
}

func initializationActivity(opts Options, record *Record) (active bool, detail string, known bool) {
	raw := strings.TrimSpace(record.ClaimStartedAt)
	if raw == "" {
		raw = strings.TrimSpace(record.UpdatedAt)
	}
	if raw == "" {
		return false, "owner initialization has no recorded start timestamp", false
	}
	started, err := time.Parse(time.RFC3339Nano, raw)
	if err != nil {
		return false, "owner initialization timestamp is invalid", false
	}
	age := opts.Now().Sub(started)
	if age < 0 {
		age = 0
	}
	staleAfter := opts.StaleAfter
	if staleAfter <= 0 {
		staleAfter = DefaultStaleAfter
	}
	rounded := age.Round(time.Second)
	if age < staleAfter {
		return true, fmt.Sprintf("owner initialization appears active (started %s ago)", rounded), true
	}
	return false, fmt.Sprintf("owner initialization is %s (started %s ago)", interruptedInitializationLabel, rounded), true
}

func isDeletedDocument(doc map[string]any) bool {
	if value, ok := doc["isDeleted"].(bool); ok && value {
		return true
	}
	if value, ok := doc["deletedAt"].(string); ok && strings.TrimSpace(value) != "" {
		return true
	}
	return false
}

func isActiveContributor(doc map[string]any) bool {
	return !isDeletedDocument(doc)
}

func isOwnerRole(doc map[string]any) bool {
	role, _ := doc["role"].(string)
	switch strings.ToLower(strings.TrimSpace(role)) {
	case "owner", "admin", "administrator":
		return true
	default:
		return false
	}
}

func contributorMatchesIdentity(doc map[string]any, provider, userID string) bool {
	storedUserID, _ := doc["userId"].(string)
	storedProvider, _ := doc["identityProvider"].(string)
	return identityMatches(provider, userID, storedProvider, storedUserID)
}

func activeOwnerDocs(contributors []map[string]any) []map[string]any {
	owners := make([]map[string]any, 0)
	for _, doc := range contributors {
		if isActiveContributor(doc) && isOwnerRole(doc) {
			owners = append(owners, doc)
		}
	}
	return owners
}

func findMatchingContributor(contributors []map[string]any, id identity) (map[string]any, error) {
	var matches []map[string]any
	for _, doc := range contributors {
		if isActiveContributor(doc) && contributorMatchesIdentity(doc, id.Provider, id.UserID) {
			matches = append(matches, doc)
		}
	}
	if len(matches) > 1 {
		return nil, fmt.Errorf("multiple active contributor records match %s/%s", id.Provider, id.UserID)
	}
	if len(matches) == 1 {
		return matches[0], nil
	}
	return nil, nil
}

func contributorIDFor(householdID string, id identity) string {
	return ids.UUID5(ids.NamespaceURL, "contributor|"+householdID+"|"+id.UserID)
}

func legacyUnboundOwnerDocs(contributors []map[string]any) []map[string]any {
	legacy := make([]map[string]any, 0)
	for _, owner := range activeOwnerDocs(contributors) {
		if strings.TrimSpace(stringField(owner, "userId")) == "" {
			legacy = append(legacy, owner)
		}
	}
	return legacy
}

func selectRepairContributor(contributors []map[string]any, id identity) (map[string]any, error) {
	found, err := findMatchingContributor(contributors, id)
	if err != nil || found != nil {
		return found, err
	}
	legacy := legacyUnboundOwnerDocs(contributors)
	if len(legacy) > 1 {
		return nil, fmt.Errorf("multiple legacy Owner records without userId exist; resolve duplicates manually before repair")
	}
	if len(legacy) == 1 {
		return legacy[0], nil
	}
	return nil, nil
}

func stringField(doc map[string]any, key string) string {
	value, _ := doc[key].(string)
	return value
}

func buildOwnerContributor(
	householdID string,
	existing map[string]any,
	id identity,
	preferredContributorID, now string,
) (map[string]any, string) {
	if existing != nil {
		updated := cloneMap(existing)
		updated["role"] = RoleOwner
		if _, ok := updated["status"].(string); !ok {
			updated["status"] = "active"
		}
		if provider, ok := updated["identityProvider"].(string); !ok || strings.TrimSpace(provider) == "" {
			updated["identityProvider"] = id.Provider
		}
		updated["userId"] = id.UserID
		updated["updatedAt"] = now
		delete(updated, "isDeleted")
		delete(updated, "deletedAt")
		contributorID, _ := updated["id"].(string)
		return updated, contributorID
	}
	contributorID := strings.TrimSpace(preferredContributorID)
	if contributorID == "" {
		contributorID = contributorIDFor(householdID, id)
	}
	created := map[string]any{
		"id":               contributorID,
		"householdId":      householdID,
		"userId":           id.UserID,
		"identityProvider": id.Provider,
		"name":             id.UserID,
		"role":             RoleOwner,
		"status":           "active",
		"createdAt":        now,
		"updatedAt":        now,
	}
	return created, contributorID
}

func cloneMap(source map[string]any) map[string]any {
	clone := make(map[string]any, len(source))
	for key, value := range source {
		clone[key] = value
	}
	return clone
}

func requireYesForMutation(opts Options, action string) bool {
	if dryRun(opts) || opts.Yes {
		return true
	}
	opts.Log.Error("Refusing to " + action + " without explicit confirmation; re-run with --yes to apply (or --dry-run to inspect).")
	return false
}

type contributorSnapshot struct {
	exists           bool
	userID           string
	identityProvider string
	role             string
	deleted          bool
}

type membershipPlan struct {
	contributorID string
	needsWrite    bool
	create        bool
	snapshot      contributorSnapshot
}

func snapshotContributor(doc map[string]any) contributorSnapshot {
	if doc == nil {
		return contributorSnapshot{}
	}
	return contributorSnapshot{
		exists:           true,
		userID:           stringField(doc, "userId"),
		identityProvider: stringField(doc, "identityProvider"),
		role:             stringField(doc, "role"),
		deleted:          !isActiveContributor(doc),
	}
}

func matchesContributorSnapshot(doc map[string]any, snapshot contributorSnapshot) bool {
	if doc == nil || !snapshot.exists {
		return false
	}
	return snapshotContributor(doc) == snapshot
}

func buildMembershipPlan(
	opts Options,
	contributors []map[string]any,
	id identity,
	targetHousehold, preferredContributorID string,
) (membershipPlan, bool) {
	if err := ensureNoConflictingOwner(opts, contributors, id); err != nil {
		return membershipPlan{}, false
	}
	found, err := findMatchingContributor(contributors, id)
	if err != nil {
		opts.Log.Error(err.Error())
		return membershipPlan{}, false
	}
	ownerDoc := firstActiveOwnerMatching(contributors, id)
	if found != nil && ownerDoc != nil {
		return membershipPlan{contributorID: stringField(found, "id")}, true
	}
	var existing map[string]any
	if found != nil {
		existing = found
	} else {
		existing, err = selectRepairContributor(contributors, id)
		if err != nil {
			opts.Log.Error(err.Error())
			return membershipPlan{}, false
		}
	}
	if existing != nil {
		return membershipPlan{
			contributorID: stringField(existing, "id"),
			needsWrite:    true,
			create:        false,
			snapshot:      snapshotContributor(existing),
		}, true
	}
	contributorID := strings.TrimSpace(preferredContributorID)
	if contributorID == "" {
		contributorID = contributorIDFor(targetHousehold, id)
	}
	return membershipPlan{
		contributorID: contributorID,
		needsWrite:    true,
		create:        true,
	}, true
}

func ensureNoConflictingOwner(opts Options, contributors []map[string]any, id identity) error {
	owners := activeOwnerDocs(contributors)
	matching := 0
	legacy := 0
	for _, owner := range owners {
		if contributorMatchesIdentity(owner, id.Provider, id.UserID) {
			matching++
			continue
		}
		if strings.TrimSpace(stringField(owner, "userId")) == "" {
			legacy++
			continue
		}
		opts.Log.Error("Household already has an active Owner with a different identity; repair never overwrites an active owner.")
		return errors.New("conflicting active owner")
	}
	if legacy > 1 {
		opts.Log.Error("Household has multiple legacy Owner records without userId; resolve duplicates manually before repair.")
		return errors.New("ambiguous legacy owners")
	}
	if matching > 1 {
		opts.Log.Error("Household has multiple active Owner memberships for the requested identity; resolve duplicates manually before repair.")
		return errors.New("duplicate matching active owners")
	}
	return nil
}

func firstActiveOwnerMatching(contributors []map[string]any, id identity) map[string]any {
	for _, owner := range activeOwnerDocs(contributors) {
		if contributorMatchesIdentity(owner, id.Provider, id.UserID) {
			return owner
		}
	}
	return nil
}

type ownerReservation struct {
	previous       *Record
	reservation    Record
	reservationVer string
}

func newReservationRecord(
	existing *Record,
	id identity,
	householdID, contributorID, claimMode, now string,
) Record {
	if existing == nil {
		return Record{
			ID:               OwnerDocumentID,
			IdentityProvider: id.Provider,
			UserID:           id.UserID,
			Status:           StatusInitializing,
			HouseholdID:      householdID,
			ContributorID:    contributorID,
			SchemaVersion:    1,
			CreatedAt:        now,
			UpdatedAt:        now,
			ClaimToken:       newClaimToken(),
			ClaimStartedAt:   now,
			ClaimMode:        claimMode,
		}
	}
	record := existing.clone()
	record.IdentityProvider = id.Provider
	record.UserID = id.UserID
	record.Status = StatusInitializing
	record.HouseholdID = householdID
	record.ContributorID = contributorID
	if record.SchemaVersion == 0 {
		record.SchemaVersion = 1
	}
	if record.CreatedAt == "" {
		record.CreatedAt = now
	}
	record.UpdatedAt = now
	record.ClaimToken = newClaimToken()
	record.ClaimStartedAt = now
	record.ClaimMode = claimMode
	record.ClaimedAt = ""
	return record
}

func reserveOwner(
	ctx context.Context,
	opts Options,
	existing *Record,
	existingVersion string,
	record Record,
) (*ownerReservation, error) {
	if existing == nil {
		version, err := opts.Store.CreateOwner(ctx, record)
		if err == nil {
			return &ownerReservation{reservation: record, reservationVer: version}, nil
		}
		current, readErr := opts.Store.GetOwnerVersioned(ctx)
		if readErr != nil {
			return nil, fmt.Errorf("%w: verify owner reservation: %v", errAmbiguousOutcome, readErr)
		}
		if current != nil && reservationRecordMatches(current.Record, record) {
			return &ownerReservation{reservation: record, reservationVer: current.Version}, nil
		}
		if current != nil {
			return nil, ErrConflict
		}
		return nil, err
	}
	version, err := opts.Store.ReplaceOwner(ctx, record, existingVersion)
	if err == nil {
		previous := existing.clone()
		return &ownerReservation{
			previous:       &previous,
			reservation:    record,
			reservationVer: version,
		}, nil
	}
	current, readErr := opts.Store.GetOwnerVersioned(ctx)
	if readErr != nil {
		return nil, fmt.Errorf("%w: verify owner reservation: %v", errAmbiguousOutcome, readErr)
	}
	if current != nil && reservationRecordMatches(current.Record, record) {
		previous := existing.clone()
		return &ownerReservation{
			previous:       &previous,
			reservation:    record,
			reservationVer: current.Version,
		}, nil
	}
	if current != nil &&
		current.Version == existingVersion &&
		reservationRecordMatches(current.Record, *existing) {
		return nil, err
	}
	return nil, ErrConflict
}

func reservationRecordMatches(got, want Record) bool {
	return got.ID == want.ID &&
		got.IdentityProvider == want.IdentityProvider &&
		got.UserID == want.UserID &&
		got.Status == want.Status &&
		got.HouseholdID == want.HouseholdID &&
		got.ContributorID == want.ContributorID &&
		got.ClaimToken == want.ClaimToken &&
		got.ClaimStartedAt == want.ClaimStartedAt &&
		got.ClaimMode == want.ClaimMode &&
		got.ClaimedAt == want.ClaimedAt
}

func finalizedRecordMatches(got, want Record) bool {
	return got.ID == want.ID &&
		got.IdentityProvider == want.IdentityProvider &&
		got.UserID == want.UserID &&
		got.Status == StatusClaimed &&
		got.HouseholdID == want.HouseholdID &&
		got.ContributorID == want.ContributorID &&
		got.ClaimToken == "" &&
		got.ClaimStartedAt == "" &&
		got.ClaimMode == ""
}

func checkReservationActive(ctx context.Context, opts Options, reservation *ownerReservation) error {
	if reservation == nil {
		return nil
	}
	current, err := opts.Store.GetOwnerVersioned(ctx)
	if err != nil {
		return fmt.Errorf("%w: verify owner reservation: %v", errAmbiguousOutcome, err)
	}
	if current == nil ||
		current.Version != reservation.reservationVer ||
		!reservationRecordMatches(current.Record, reservation.reservation) {
		return fmt.Errorf("%w: owner reservation is no longer active", ErrConflict)
	}
	return nil
}

func cancelReservation(ctx context.Context, opts Options, reservation *ownerReservation) error {
	current, err := opts.Store.GetOwnerVersioned(ctx)
	if err != nil {
		return fmt.Errorf("%w: verify reservation rollback: %v", errAmbiguousOutcome, err)
	}
	if current == nil ||
		current.Version != reservation.reservationVer ||
		!reservationRecordMatches(current.Record, reservation.reservation) {
		return ErrConflict
	}
	if reservation.previous == nil {
		removed, deleteErr := opts.Store.DeleteOwner(ctx, reservation.reservationVer)
		if deleteErr == nil && removed {
			return nil
		}
		return reconcileDeletedReservation(ctx, opts, reservation, deleteErr)
	}
	_, replaceErr := opts.Store.ReplaceOwner(ctx, *reservation.previous, reservation.reservationVer)
	if replaceErr == nil {
		return nil
	}
	return reconcileRestoredReservation(ctx, opts, reservation, replaceErr)
}

func reconcileDeletedReservation(
	ctx context.Context,
	opts Options,
	reservation *ownerReservation,
	deleteErr error,
) error {
	current, readErr := opts.Store.GetOwnerVersioned(ctx)
	if readErr != nil {
		return fmt.Errorf("%w: verify reservation rollback: %v", errAmbiguousOutcome, readErr)
	}
	if current == nil {
		return nil
	}
	if deleteErr != nil && reservationRecordMatches(current.Record, reservation.reservation) {
		return deleteErr
	}
	return ErrConflict
}

func reconcileRestoredReservation(
	ctx context.Context,
	opts Options,
	reservation *ownerReservation,
	replaceErr error,
) error {
	current, readErr := opts.Store.GetOwnerVersioned(ctx)
	if readErr != nil {
		return fmt.Errorf("%w: verify reservation rollback: %v", errAmbiguousOutcome, readErr)
	}
	if current != nil && reservationRecordMatches(current.Record, *reservation.previous) {
		return nil
	}
	if current != nil && reservationRecordMatches(current.Record, reservation.reservation) {
		return replaceErr
	}
	return ErrConflict
}

func applyFreshReservation(
	ctx context.Context,
	opts Options,
	id identity,
	targetHousehold string,
	reservation *ownerReservation,
) error {
	contributors, err := opts.Store.ListContributors(ctx, targetHousehold)
	if err != nil {
		if cancelErr := cancelReservation(ctx, opts, reservation); cancelErr != nil {
			return fmt.Errorf("load contributors: %w (reservation rollback failed: %v)", err, cancelErr)
		}
		return fmt.Errorf("load contributors: %w", err)
	}
	plan, ok := buildMembershipPlan(
		opts,
		contributors,
		id,
		targetHousehold,
		reservation.reservation.ContributorID,
	)
	if !ok {
		if cancelErr := cancelReservation(ctx, opts, reservation); cancelErr != nil {
			return fmt.Errorf("owner recovery conflicted and reservation rollback failed: %w", cancelErr)
		}
		return errors.New("owner recovery conflicted with household membership state")
	}
	return applyMembershipAndComplete(ctx, opts, id, targetHousehold, plan, reservation)
}

type contributorChange struct {
	created       bool
	contributorID string
	previousDoc   map[string]any
	appliedDoc    map[string]any
	newVersion    string
}

func applyMembershipAndComplete(
	ctx context.Context,
	opts Options,
	id identity,
	targetHousehold string,
	plan membershipPlan,
	reservation *ownerReservation,
) error {
	if err := checkReservationActive(ctx, opts, reservation); err != nil {
		return err
	}
	now := timestamp(opts)
	change, err := applyContributorChangeChecked(
		ctx,
		opts,
		id,
		targetHousehold,
		plan,
		now,
		reservation,
	)
	if err != nil {
		return handleContributorApplyError(ctx, opts, reservation, err)
	}
	if plan.needsWrite {
		if err := validateAppliedMembership(
			ctx,
			opts,
			id,
			targetHousehold,
			plan.contributorID,
			reservation,
			change,
		); err != nil {
			return err
		}
	}
	return finalizeMembershipReservation(
		ctx,
		opts,
		targetHousehold,
		plan.contributorID,
		reservation,
		change,
		now,
	)
}

func handleContributorApplyError(
	ctx context.Context,
	opts Options,
	reservation *ownerReservation,
	applyErr error,
) error {
	if errors.Is(applyErr, errAmbiguousOutcome) || errors.Is(applyErr, ErrConflict) {
		return applyErr
	}
	if cancelErr := cancelReservation(ctx, opts, reservation); cancelErr != nil {
		return fmt.Errorf("%w (reservation rollback failed: %v)", applyErr, cancelErr)
	}
	return applyErr
}

func validateAppliedMembership(
	ctx context.Context,
	opts Options,
	id identity,
	targetHousehold, contributorID string,
	reservation *ownerReservation,
	change contributorChange,
) error {
	if err := checkReservationActive(ctx, opts, reservation); err != nil {
		return err
	}
	err := validateMembershipAfterWrite(ctx, opts, id, targetHousehold, contributorID)
	if err == nil || errors.Is(err, errAmbiguousOutcome) {
		return err
	}
	if compensationErr := compensateAndCancel(
		ctx,
		opts,
		targetHousehold,
		reservation,
		change,
	); compensationErr != nil {
		return fmt.Errorf("%w (compensation failed: %v)", err, compensationErr)
	}
	return err
}

func finalizeMembershipReservation(
	ctx context.Context,
	opts Options,
	targetHousehold, contributorID string,
	reservation *ownerReservation,
	change contributorChange,
	now string,
) error {
	finalized := reservation.reservation.clone()
	finalized.Status = StatusClaimed
	finalized.HouseholdID = targetHousehold
	finalized.ContributorID = contributorID
	finalized.UpdatedAt = now
	finalized.ClaimedAt = now
	finalized.ClaimToken = ""
	finalized.ClaimStartedAt = ""
	finalized.ClaimMode = ""
	_, err := opts.Store.ReplaceOwner(ctx, finalized, reservation.reservationVer)
	if err == nil {
		return nil
	}
	state, readErr := reconcileOwnerAction(ctx, opts, reservation, func(record Record) bool {
		return finalizedRecordMatches(record, finalized)
	})
	if state == ownerWriteCommitted {
		return nil
	}
	if state != ownerWriteActive {
		if readErr != nil {
			return fmt.Errorf("%w: finalize owner recovery failed: %v", readErr, err)
		}
		return fmt.Errorf("finalize owner recovery was superseded or could not be confirmed: %v", err)
	}
	if compensationErr := compensateAndCancel(
		ctx,
		opts,
		targetHousehold,
		reservation,
		change,
	); compensationErr != nil {
		return fmt.Errorf("finalize owner recovery failed: %v (membership compensation failed: %v)", err, compensationErr)
	}
	return fmt.Errorf("finalize owner recovery failed: %v; no membership changes were kept", err)
}

type ownerWriteState int

const (
	ownerWriteActive ownerWriteState = iota
	ownerWriteCommitted
	ownerWriteSuperseded
)

func reconcileOwnerAction(
	ctx context.Context,
	opts Options,
	reservation *ownerReservation,
	matches func(Record) bool,
) (ownerWriteState, error) {
	current, err := opts.Store.GetOwnerVersioned(ctx)
	if err != nil {
		return ownerWriteSuperseded, fmt.Errorf("%w: verify owner write: %v", errAmbiguousOutcome, err)
	}
	if current == nil {
		return ownerWriteSuperseded, nil
	}
	if matches(current.Record) {
		return ownerWriteCommitted, nil
	}
	if current.Version == reservation.reservationVer &&
		reservationRecordMatches(current.Record, reservation.reservation) {
		return ownerWriteActive, nil
	}
	return ownerWriteSuperseded, nil
}

func compensateAndCancel(
	ctx context.Context,
	opts Options,
	targetHousehold string,
	reservation *ownerReservation,
	change contributorChange,
) error {
	if err := compensateContributor(ctx, opts, targetHousehold, change); err != nil {
		return err
	}
	return cancelReservation(ctx, opts, reservation)
}

func validateMembershipAfterWrite(
	ctx context.Context,
	opts Options,
	id identity,
	targetHousehold, contributorID string,
) error {
	contributors, err := opts.Store.ListContributors(ctx, targetHousehold)
	if err != nil {
		return fmt.Errorf("%w: recheck contributors: %v", errAmbiguousOutcome, err)
	}
	plan, ok := buildMembershipPlan(
		opts,
		contributors,
		id,
		targetHousehold,
		contributorID,
	)
	if !ok || plan.needsWrite || plan.contributorID != contributorID {
		return errors.New("Owner membership changed concurrently during recovery")
	}
	return nil
}

func applyContributorChange(
	ctx context.Context,
	opts Options,
	id identity,
	targetHousehold string,
	plan membershipPlan,
	now string,
) (contributorChange, error) {
	return applyContributorChangeChecked(ctx, opts, id, targetHousehold, plan, now, nil)
}

func applyContributorChangeChecked(
	ctx context.Context,
	opts Options,
	id identity,
	targetHousehold string,
	plan membershipPlan,
	now string,
	reservation *ownerReservation,
) (contributorChange, error) {
	if !plan.needsWrite {
		return contributorChange{}, nil
	}
	if plan.create {
		document, _ := buildOwnerContributor(targetHousehold, nil, id, plan.contributorID, now)
		if err := checkReservationActive(ctx, opts, reservation); err != nil {
			return contributorChange{}, err
		}
		version, err := opts.Store.CreateContributor(ctx, targetHousehold, document)
		if err == nil {
			return contributorChange{
				created:       true,
				contributorID: plan.contributorID,
				appliedDoc:    document,
				newVersion:    version,
			}, nil
		}
		return reconcileContributorCreation(
			ctx,
			opts,
			targetHousehold,
			plan.contributorID,
			document,
			err,
		)
	}
	current, err := opts.Store.GetContributorVersioned(ctx, targetHousehold, plan.contributorID)
	if err != nil {
		return contributorChange{}, fmt.Errorf("read Owner membership: %w", err)
	}
	if current == nil {
		return contributorChange{}, errors.New("Owner membership changed concurrently")
	}
	if !matchesContributorSnapshot(current.Document, plan.snapshot) {
		return contributorChange{}, errors.New("Owner membership identity, role, or deletion state changed concurrently")
	}
	updated, contributorID := buildOwnerContributor(
		targetHousehold,
		current.Document,
		id,
		plan.contributorID,
		now,
	)
	if err := checkReservationActive(ctx, opts, reservation); err != nil {
		return contributorChange{}, err
	}
	version, err := opts.Store.ReplaceContributor(ctx, targetHousehold, updated, current.Version)
	previous := cloneMap(current.Document)
	if err == nil {
		return contributorChange{
			contributorID: contributorID,
			previousDoc:   previous,
			appliedDoc:    updated,
			newVersion:    version,
		}, nil
	}
	return reconcileContributorUpdate(
		ctx,
		opts,
		targetHousehold,
		contributorID,
		previous,
		updated,
		err,
	)
}

func contributorDocumentsEquivalent(got, want map[string]any) bool {
	return contributorCanonicalJSON(got) == contributorCanonicalJSON(want)
}

func contributorCanonicalJSON(document map[string]any) string {
	cleaned := make(map[string]any, len(document))
	for key, value := range document {
		if strings.HasPrefix(key, "_") {
			continue
		}
		cleaned[key] = value
	}
	encoded, err := json.Marshal(cleaned)
	if err != nil {
		return fmt.Sprintf("%#v", cleaned)
	}
	return string(encoded)
}

func reconcileContributorCreation(
	ctx context.Context,
	opts Options,
	targetHousehold, contributorID string,
	intended map[string]any,
	writeErr error,
) (contributorChange, error) {
	current, readErr := opts.Store.GetContributorVersioned(ctx, targetHousehold, contributorID)
	if readErr != nil {
		return contributorChange{}, fmt.Errorf("%w: create Owner membership: %v", errAmbiguousOutcome, readErr)
	}
	if current == nil {
		return contributorChange{}, fmt.Errorf("create Owner membership: %w", writeErr)
	}
	if !contributorDocumentsEquivalent(current.Document, intended) {
		return contributorChange{}, fmt.Errorf("%w: created Owner membership changed concurrently", errAmbiguousOutcome)
	}
	return contributorChange{
		created:       true,
		contributorID: contributorID,
		appliedDoc:    intended,
		newVersion:    current.Version,
	}, nil
}

func reconcileContributorUpdate(
	ctx context.Context,
	opts Options,
	targetHousehold, contributorID string,
	previous, updated map[string]any,
	writeErr error,
) (contributorChange, error) {
	current, readErr := opts.Store.GetContributorVersioned(ctx, targetHousehold, contributorID)
	if readErr != nil {
		return contributorChange{}, fmt.Errorf("%w: update Owner membership: %v", errAmbiguousOutcome, readErr)
	}
	if current == nil {
		return contributorChange{}, fmt.Errorf("update Owner membership changed concurrently: %v", writeErr)
	}
	if contributorDocumentsEquivalent(current.Document, updated) {
		return contributorChange{
			contributorID: contributorID,
			previousDoc:   previous,
			appliedDoc:    updated,
			newVersion:    current.Version,
		}, nil
	}
	if contributorDocumentsEquivalent(current.Document, previous) ||
		(snapshotContributor(current.Document) == snapshotContributor(previous) &&
			!contributorDocumentsEquivalent(current.Document, updated)) {
		if errors.Is(writeErr, ErrConflict) {
			return contributorChange{}, fmt.Errorf("update Owner membership changed concurrently: %v", writeErr)
		}
		return contributorChange{}, fmt.Errorf("update Owner membership changed concurrently: %v", writeErr)
	}
	if errors.Is(writeErr, ErrConflict) {
		return contributorChange{}, fmt.Errorf("update Owner membership changed concurrently: %v", writeErr)
	}
	return contributorChange{}, fmt.Errorf("%w: updated Owner membership changed concurrently", errAmbiguousOutcome)
}

func compensateContributor(
	ctx context.Context,
	opts Options,
	targetHousehold string,
	change contributorChange,
) error {
	if change.contributorID == "" {
		return nil
	}
	if change.created {
		removed, err := opts.Store.DeleteContributor(
			ctx,
			targetHousehold,
			change.contributorID,
			change.newVersion,
		)
		if err == nil && removed {
			return nil
		}
		return reconcileCreatedCompensation(ctx, opts, targetHousehold, change, err)
	}
	if change.previousDoc == nil {
		return nil
	}
	_, err := opts.Store.ReplaceContributor(
		ctx,
		targetHousehold,
		change.previousDoc,
		change.newVersion,
	)
	if err == nil {
		return nil
	}
	return reconcileUpdatedCompensation(ctx, opts, targetHousehold, change, err)
}

func reconcileCreatedCompensation(
	ctx context.Context,
	opts Options,
	targetHousehold string,
	change contributorChange,
	deleteErr error,
) error {
	current, readErr := opts.Store.GetContributorVersioned(
		ctx,
		targetHousehold,
		change.contributorID,
	)
	if readErr != nil {
		return fmt.Errorf("%w: verify Owner membership deletion: %v", errAmbiguousOutcome, readErr)
	}
	if current == nil {
		return nil
	}
	if deleteErr != nil && contributorDocumentsEquivalent(current.Document, change.appliedDoc) {
		return deleteErr
	}
	return errors.New("created Owner membership changed concurrently")
}

func reconcileUpdatedCompensation(
	ctx context.Context,
	opts Options,
	targetHousehold string,
	change contributorChange,
	replaceErr error,
) error {
	current, readErr := opts.Store.GetContributorVersioned(
		ctx,
		targetHousehold,
		change.contributorID,
	)
	if readErr != nil {
		return fmt.Errorf("%w: verify Owner membership restore: %v", errAmbiguousOutcome, readErr)
	}
	if current == nil {
		return fmt.Errorf("%w: restored Owner membership disappeared", errAmbiguousOutcome)
	}
	if contributorDocumentsEquivalent(current.Document, change.previousDoc) {
		return nil
	}
	if replaceErr != nil && contributorDocumentsEquivalent(current.Document, change.appliedDoc) {
		return replaceErr
	}
	return errors.New("updated Owner membership changed concurrently")
}

func runRepair(ctx context.Context, opts Options) int {
	id, err := parseIdentity(opts.IdentityProvider, opts.UserID)
	if err != nil {
		opts.Log.Error(err.Error())
		return ExitUsage
	}
	householdID := strings.TrimSpace(opts.HouseholdID)
	state, err := loadState(ctx, opts.Store, householdID)
	if err != nil {
		opts.Log.Error(inspectOwnerStateErrorPrefix + err.Error())
		return 1
	}
	return repairState(ctx, opts, id, householdID, state)
}

func repairState(ctx context.Context, opts Options, id identity, householdID string, state ownerState) int {
	if state.owner == nil {
		return repairWithoutRecord(ctx, opts, id, householdID, state)
	}
	switch state.owner.Status {
	case StatusPending:
		return repairPendingRecord(ctx, opts, id, householdID, state)
	case StatusClaimed:
		return repairClaimedRecord(ctx, opts, id, householdID, state)
	case StatusInitializing:
		return repairInterruptedInitialization(ctx, opts, householdID, state)
	default:
		opts.Log.Error("Owner bootstrap is in an unsupported state (" + stateName(state.owner) + "); inspect the record and repair it explicitly before retrying.")
		return 1
	}
}

func repairWithoutRecord(ctx context.Context, opts Options, id identity, householdID string, state ownerState) int {
	if len(state.households) == 0 {
		if !requireYesForMutation(opts, "install an owner bootstrap") {
			return 1
		}
		now := timestamp(opts)
		record := Record{
			ID:               OwnerDocumentID,
			IdentityProvider: id.Provider,
			UserID:           id.UserID,
			Status:           StatusPending,
			SchemaVersion:    1,
			CreatedAt:        now,
			UpdatedAt:        now,
		}
		if dryRun(opts) {
			fmt.Fprintf(opts.Out, "[dry-run] Would create pending owner bootstrap for %s/%s.\n", id.Provider, id.UserID)
			return 0
		}
		if _, err := opts.Store.CreateOwner(ctx, record); err != nil {
			return reportRepairError(opts, "create owner bootstrap", err)
		}
		return reportRepairSuccess(opts, "Installed pending owner bootstrap for "+id.Provider+"/"+id.UserID+".")
	}
	if householdID == "" {
		opts.Log.Error("Households exist without an owner bootstrap; provide --household <id> explicitly to repair.")
		return 1
	}
	contributors, ok := loadHouseholdContributors(ctx, opts, state, householdID)
	if !ok {
		return 1
	}
	plan, ok := buildMembershipPlan(opts, contributors, id, householdID, "")
	if !ok {
		return 1
	}
	if !plan.needsWrite {
		return createClaimedRecordForExistingOwner(ctx, opts, id, householdID, plan.contributorID)
	}
	return reserveAndRecover(ctx, opts, recoveryRequest{
		id:              id,
		targetHousehold: householdID,
		plan:            plan,
		claimMode:       claimModeRepair,
	})
}

func createClaimedRecordForExistingOwner(
	ctx context.Context,
	opts Options,
	id identity,
	householdID, contributorID string,
) int {
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would create claimed owner record for household %s contributor %s.\n", householdID, contributorID)
		return 0
	}
	if !requireYesForMutation(opts, "create the claimed owner record") {
		return 1
	}
	now := timestamp(opts)
	record := Record{
		ID:               OwnerDocumentID,
		IdentityProvider: id.Provider,
		UserID:           id.UserID,
		Status:           StatusClaimed,
		HouseholdID:      householdID,
		ContributorID:    contributorID,
		SchemaVersion:    1,
		CreatedAt:        now,
		ClaimedAt:        now,
		UpdatedAt:        now,
	}
	if _, err := opts.Store.CreateOwner(ctx, record); err != nil {
		return reportRepairError(opts, "create claimed owner record", err)
	}
	return reportRepairSuccess(opts, "Linked owner bootstrap to existing Owner membership "+contributorID+" in household "+householdID+".")
}

type recoveryRequest struct {
	id              identity
	targetHousehold string
	existing        *Record
	existingVersion string
	plan            membershipPlan
	claimMode       string
}

func reserveAndRecover(ctx context.Context, opts Options, request recoveryRequest) int {
	if dryRun(opts) {
		printDryRunPlan(opts, request.targetHousehold, request.plan, request.existing != nil)
		return 0
	}
	action := "restore Owner membership for household " + request.targetHousehold
	if request.existing != nil {
		action = "reserve and apply guarded owner recovery for household " + request.targetHousehold
	}
	if !requireYesForMutation(opts, action) {
		return 1
	}
	now := timestamp(opts)
	record := newReservationRecord(
		request.existing,
		request.id,
		request.targetHousehold,
		request.plan.contributorID,
		request.claimMode,
		now,
	)
	reservation, err := reserveOwner(ctx, opts, request.existing, request.existingVersion, record)
	if err != nil {
		return reportRepairError(opts, "reserve owner recovery", err)
	}
	if err := applyFreshReservation(ctx, opts, request.id, request.targetHousehold, reservation); err != nil {
		return reportRepairError(opts, "apply owner recovery", err)
	}
	if request.existing == nil {
		return reportRepairSuccess(opts, "Restored Owner membership "+request.plan.contributorID+" and recorded owner bootstrap for household "+request.targetHousehold+".")
	}
	return reportRepairSuccess(opts, "Restored Owner membership for household "+request.targetHousehold+" and updated owner bootstrap.")
}

func printDryRunPlan(opts Options, targetHousehold string, plan membershipPlan, reselect bool) {
	if reselect {
		fmt.Fprintf(opts.Out, "[dry-run] Would reserve/update owner bootstrap with a new operation token for household %s.\n", targetHousehold)
	} else {
		fmt.Fprintf(opts.Out, "[dry-run] Would create a fenced owner bootstrap reservation for household %s.\n", targetHousehold)
	}
	if plan.needsWrite {
		verb := "upsert"
		if plan.create {
			verb = "create"
		}
		fmt.Fprintf(opts.Out, "[dry-run] Would %s Owner contributor %s for the configured identity in household %s.\n",
			verb, plan.contributorID, targetHousehold)
	}
	fmt.Fprintf(opts.Out, "[dry-run] Would finalize owner bootstrap for household %s contributor %s.\n", targetHousehold, plan.contributorID)
}

func buildClaimedRecord(existing Record, id identity, householdID, contributorID, now string) Record {
	createdAt := existing.CreatedAt
	if createdAt == "" {
		createdAt = now
	}
	schemaVersion := existing.SchemaVersion
	if schemaVersion == 0 {
		schemaVersion = 1
	}
	return Record{
		ID:               OwnerDocumentID,
		IdentityProvider: id.Provider,
		UserID:           id.UserID,
		Status:           StatusClaimed,
		HouseholdID:      householdID,
		ContributorID:    contributorID,
		SchemaVersion:    schemaVersion,
		CreatedAt:        createdAt,
		ClaimedAt:        now,
		UpdatedAt:        now,
	}
}

func repairPendingRecord(ctx context.Context, opts Options, id identity, householdID string, state ownerState) int {
	record := *state.owner
	identityChanged := !recordMatches(&record, id)
	if identityChanged && !opts.Replace {
		opts.Log.Error("Pending owner bootstrap belongs to a different identity; add --replace to explicitly replace it.")
		return 1
	}
	if len(state.households) == 0 {
		return repairPendingWithoutHouseholds(ctx, opts, id, state, identityChanged)
	}
	if householdID == "" {
		opts.Log.Error("Households exist while owner bootstrap is pending; provide --household <id> explicitly.")
		return 1
	}
	contributors, ok := loadHouseholdContributors(ctx, opts, state, householdID)
	if !ok {
		return 1
	}
	plan, ok := buildMembershipPlan(opts, contributors, id, householdID, "")
	if !ok {
		return 1
	}
	if !plan.needsWrite {
		return updateExistingRecordToClaimed(ctx, opts, id, householdID, plan.contributorID, &record, state.ownerVersion)
	}
	return reserveAndRecover(ctx, opts, recoveryRequest{
		id:              id,
		targetHousehold: householdID,
		existing:        &record,
		existingVersion: state.ownerVersion,
		plan:            plan,
		claimMode:       claimModeRepair,
	})
}

func updateExistingRecordToClaimed(
	ctx context.Context,
	opts Options,
	id identity,
	targetHousehold, contributorID string,
	record *Record,
	version string,
) int {
	identityChanged := !recordMatches(record, id)
	if identityChanged && !opts.Replace {
		opts.Log.Error("Owner bootstrap belongs to a different identity; add --replace for an explicit guarded replacement.")
		return 1
	}
	if !identityChanged && record.Status == StatusClaimed && record.HouseholdID == targetHousehold && record.ContributorID == contributorID {
		opts.Log.Success("Owner bootstrap already matches active Owner membership " + contributorID + " in household " + targetHousehold + " (no changes).")
		return 0
	}
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would update owner bootstrap to claimed for household %s contributor %s.\n", targetHousehold, contributorID)
		return 0
	}
	if !requireYesForMutation(opts, "update the owner bootstrap record") {
		return 1
	}
	now := timestamp(opts)
	updated := buildClaimedRecord(*record, id, targetHousehold, contributorID, now)
	if identityChanged {
		updated.CreatedAt = now
	}
	if _, err := opts.Store.ReplaceOwner(ctx, updated, version); err != nil {
		return reportRepairError(opts, "update owner bootstrap record", err)
	}
	return reportRepairSuccess(opts, "Updated owner bootstrap for household "+targetHousehold+".")
}

func repairPendingWithoutHouseholds(ctx context.Context, opts Options, id identity, state ownerState, identityChanged bool) int {
	record := *state.owner
	if !identityChanged {
		opts.Log.Success(alreadyPendingPrefix + id.Provider + "/" + id.UserID + " (no changes).")
		return 0
	}
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would replace pending owner bootstrap %s/%s with %s/%s.\n",
			record.IdentityProvider, record.UserID, id.Provider, id.UserID)
		return 0
	}
	if !requireYesForMutation(opts, "replace the pending owner bootstrap identity") {
		return 1
	}
	now := timestamp(opts)
	updated := Record{
		ID:               OwnerDocumentID,
		IdentityProvider: id.Provider,
		UserID:           id.UserID,
		Status:           StatusPending,
		SchemaVersion:    record.SchemaVersion,
		CreatedAt:        record.CreatedAt,
		UpdatedAt:        now,
	}
	if updated.SchemaVersion == 0 {
		updated.SchemaVersion = 1
	}
	if updated.CreatedAt == "" {
		updated.CreatedAt = now
	}
	if _, err := opts.Store.ReplaceOwner(ctx, updated, state.ownerVersion); err != nil {
		return reportRepairError(opts, "replace pending owner bootstrap", err)
	}
	return reportRepairSuccess(opts, "Replaced pending owner bootstrap with "+id.Provider+"/"+id.UserID+".")
}

func repairClaimedRecord(ctx context.Context, opts Options, id identity, householdID string, state ownerState) int {
	record := *state.owner
	identityChanged := !recordMatches(&record, id)
	if !validateClaimedRepair(opts, record, householdID, identityChanged) {
		return 1
	}
	if len(state.households) == 0 {
		return resetClaimedWithoutHouseholds(ctx, opts, id, state, identityChanged)
	}
	targetHousehold, ok := resolveClaimedTargetHousehold(opts, record, householdID, state.households)
	if !ok {
		return 1
	}
	contributors, ok := loadHouseholdContributors(ctx, opts, state, targetHousehold)
	if !ok {
		return 1
	}
	plan, ok := buildMembershipPlan(opts, contributors, id, targetHousehold, record.ContributorID)
	if !ok {
		return 1
	}
	if plan.needsWrite && strings.TrimSpace(householdID) == "" {
		opts.Log.Error("Owner household has no active Owner membership for the configured identity; provide --household <id> explicitly to restore it.")
		return 1
	}
	if !plan.needsWrite {
		return updateExistingRecordToClaimed(ctx, opts, id, targetHousehold, plan.contributorID, &record, state.ownerVersion)
	}
	return reserveAndRecover(ctx, opts, recoveryRequest{
		id:              id,
		targetHousehold: targetHousehold,
		existing:        &record,
		existingVersion: state.ownerVersion,
		plan:            plan,
		claimMode:       claimModeRepair,
	})
}

func validateClaimedRepair(opts Options, record Record, householdID string, identityChanged bool) bool {
	if identityChanged && !opts.Replace {
		opts.Log.Error("Claimed owner bootstrap belongs to a different identity; add --replace for an explicit guarded replacement.")
		return false
	}
	if record.HouseholdID != "" && householdID != "" && record.HouseholdID != householdID {
		opts.Log.Error("Refusing to move owner recovery to a different household than the claimed record.")
		return false
	}
	return true
}

func resolveClaimedTargetHousehold(
	opts Options,
	record Record,
	householdID string,
	households []Household,
) (string, bool) {
	target := householdID
	if target == "" {
		target = record.HouseholdID
	}
	if target == "" {
		opts.Log.Error("Claimed owner bootstrap has no household link; provide --household <id> explicitly.")
		return "", false
	}
	if !hasHousehold(households, target) {
		opts.Log.Error("Claimed owner bootstrap household was not found; provide a valid existing --household <id> explicitly.")
		return "", false
	}
	return target, true
}

func loadHouseholdContributors(
	ctx context.Context,
	opts Options,
	state ownerState,
	householdID string,
) ([]map[string]any, bool) {
	if contributors := state.contributors[householdID]; contributors != nil {
		return contributors, true
	}
	loaded, err := opts.Store.ListContributors(ctx, householdID)
	if err != nil {
		opts.Log.Error("Could not load contributors: " + err.Error())
		return nil, false
	}
	return loaded, true
}

func resetClaimedWithoutHouseholds(
	ctx context.Context,
	opts Options,
	id identity,
	state ownerState,
	identityChanged bool,
) int {
	record := *state.owner
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would reset claimed owner bootstrap without households to pending for %s/%s.\n", id.Provider, id.UserID)
		return 0
	}
	if !requireYesForMutation(opts, "reset the claimed owner bootstrap") {
		return 1
	}
	now := timestamp(opts)
	updated := Record{
		ID:               OwnerDocumentID,
		IdentityProvider: id.Provider,
		UserID:           id.UserID,
		Status:           StatusPending,
		SchemaVersion:    record.SchemaVersion,
		CreatedAt:        record.CreatedAt,
		UpdatedAt:        now,
	}
	if updated.SchemaVersion == 0 {
		updated.SchemaVersion = 1
	}
	if identityChanged || updated.CreatedAt == "" {
		updated.CreatedAt = now
	}
	if _, err := opts.Store.ReplaceOwner(ctx, updated, state.ownerVersion); err != nil {
		return reportRepairError(opts, "reset claimed owner bootstrap", err)
	}
	return reportRepairSuccess(opts, "Reset claimed owner bootstrap to pending for "+id.Provider+"/"+id.UserID+".")
}

func repairInterruptedInitialization(
	ctx context.Context,
	opts Options,
	householdID string,
	state ownerState,
) int {
	record := *state.owner
	if !validateInitializationReconciliation(opts, record) {
		return 1
	}
	id, err := parseIdentity(record.IdentityProvider, record.UserID)
	if err != nil {
		opts.Log.Error("Initialization owner identity is invalid; inspect and repair manually: " + err.Error())
		return 1
	}
	mode, ok := initializationMode(opts, record)
	if !ok {
		return 1
	}
	if mode == claimModeSetup && len(state.households) == 0 {
		return resetInterruptedSetupWithoutHousehold(ctx, opts, id, state)
	}
	targetHousehold, ok := resolveRecoveryHousehold(opts, record, householdID, state.households)
	if !ok {
		return 1
	}
	contributors, ok := loadHouseholdContributors(ctx, opts, state, targetHousehold)
	if !ok {
		return 1
	}
	plan, ok := buildMembershipPlan(opts, contributors, id, targetHousehold, record.ContributorID)
	if !ok {
		return 1
	}
	if dryRun(opts) {
		printDryRunPlan(opts, targetHousehold, plan, true)
		return 0
	}
	if !requireYesForMutation(opts, "reconcile interrupted owner initialization") {
		return 1
	}
	now := timestamp(opts)
	reservationRecord := record.clone()
	reservationRecord.Status = StatusInitializing
	reservationRecord.ClaimMode = mode
	reservationRecord.HouseholdID = targetHousehold
	reservationRecord.ContributorID = plan.contributorID
	reservationRecord.UpdatedAt = now
	reservationRecord.ClaimToken = newClaimToken()
	reservationRecord.ClaimStartedAt = now
	reservation, err := reserveOwner(ctx, opts, &record, state.ownerVersion, reservationRecord)
	if err != nil {
		return reportRepairError(opts, "fence interrupted owner initialization", err)
	}
	if err := applyFreshReservation(ctx, opts, id, targetHousehold, reservation); err != nil {
		return reportRepairError(opts, "reconcile interrupted owner initialization", err)
	}
	return reportRepairSuccess(opts, "Reconciled interrupted owner initialization for household "+targetHousehold+".")
}

func validateInitializationReconciliation(opts Options, record Record) bool {
	active, detail, known := initializationActivity(opts, &record)
	if known && active {
		opts.Log.Error(detail + " (" + activeInitializationMessage + "). Use --stale-after only after confirming the original process is gone.")
		return false
	}
	if !known && !opts.Replace {
		opts.Log.Error(detail + "; pass --replace --yes to explicitly reconcile an initialization whose age is unknown.")
		return false
	}
	return true
}

func initializationMode(opts Options, record Record) (string, bool) {
	mode := strings.TrimSpace(record.ClaimMode)
	if mode == "" {
		mode = claimModeSetup
	}
	if mode != claimModeSetup && mode != claimModeRepair {
		opts.Log.Error("Owner initialization has an unrecognized claim mode " + mode + "; inspect the record before repair.")
		return "", false
	}
	return mode, true
}

func resolveRecoveryHousehold(
	opts Options,
	record Record,
	householdID string,
	households []Household,
) (string, bool) {
	if record.HouseholdID != "" && householdID != "" && record.HouseholdID != householdID {
		opts.Log.Error("Refusing to reconcile initialization into a different household than the recorded target.")
		return "", false
	}
	target := householdID
	if target == "" {
		target = record.HouseholdID
	}
	if target == "" && len(households) == 1 {
		target = households[0].ID
	}
	if target == "" {
		opts.Log.Error("Interrupted initialization has no household target; provide --household <id> explicitly.")
		return "", false
	}
	if !hasHousehold(households, target) {
		opts.Log.Error("Interrupted initialization household target was not found; provide a valid existing --household <id>.")
		return "", false
	}
	return target, true
}

func resetInterruptedSetupWithoutHousehold(
	ctx context.Context,
	opts Options,
	id identity,
	state ownerState,
) int {
	record := *state.owner
	reset := record.clone()
	reset.Status = StatusPending
	reset.HouseholdID = ""
	reset.ContributorID = ""
	reset.ClaimedAt = ""
	reset.ClaimToken = ""
	reset.ClaimStartedAt = ""
	reset.ClaimMode = ""
	reset.UpdatedAt = timestamp(opts)
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would reset interrupted setup to pending for %s/%s (no household was created).\n", id.Provider, id.UserID)
		return 0
	}
	if !requireYesForMutation(opts, "reset interrupted owner initialization") {
		return 1
	}
	if _, err := opts.Store.ReplaceOwner(ctx, reset, state.ownerVersion); err != nil {
		return reportRepairError(opts, "reset interrupted owner initialization", err)
	}
	return reportRepairSuccess(opts, "Reset interrupted setup to pending for "+id.Provider+"/"+id.UserID+".")
}

func stateName(record *Record) string {
	if record == nil {
		return "absent"
	}
	return record.Status
}

func reportRepairError(opts Options, action string, err error) int {
	if errors.Is(err, ErrConflict) {
		opts.Log.Error("Could not " + action + " because state changed concurrently; re-run `memwell owner status` and retry.")
		return 1
	}
	opts.Log.Error("Could not " + action + ": " + err.Error())
	return 1
}

func reportRepairSuccess(opts Options, message string) int {
	opts.Log.Success(message)
	return 0
}
