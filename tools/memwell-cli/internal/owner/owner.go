// Package owner manages the explicit, operator-authorized initial-owner
// bootstrap record stored in Cosmos DB and provides safe status/repair checks.
package owner

import (
	"context"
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
	// StatusInitializing is the temporary claim state used by the BFF.
	StatusInitializing = "initializing"
	// StatusClaimed means the initial-owner bootstrap was consumed.
	StatusClaimed = "claimed"
	// RoleOwner is the display name stored for owner memberships.
	RoleOwner = "Owner"
	// ExitUsage is returned for invalid command usage.
	ExitUsage = 2

	inspectOwnerStateErrorPrefix = "Could not inspect owner state: "
	alreadyPendingPrefix         = "Owner bootstrap is already pending for "
	idempotentSuffix             = " (idempotent)."
)

var (
	// ErrConflict indicates a conditional or create-only write lost a race.
	ErrConflict = errors.New("owner record conflict")
	// ErrNotFound indicates an item does not exist.
	ErrNotFound = errors.New("not found")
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
}

func (r Record) clone() Record { return r }

// Household is the subset of household state needed for owner verification.
type Household struct {
	ID   string
	Name string
}

// Store is the persistence surface used by the owner command.
type Store interface {
	GetOwner(context.Context) (*Record, error)
	CreateOwner(context.Context, Record) error
	ReplaceOwner(context.Context, Record, string) error
	ListHouseholds(context.Context) ([]Household, error)
	ListContributors(context.Context, string) ([]map[string]any, error)
	UpsertContributor(context.Context, string, map[string]any) error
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

func ownerRecordMatchesIdentity(record *Record, id identity) bool {
	return recordMatches(record, id)
}

func dryRun(opts Options) bool {
	return opts.Log != nil && opts.Log.DryRun()
}

func timestamp(opts Options) string {
	return opts.Now().UTC().Format("2006-01-02T15:04:05.000000Z")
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
	if err := opts.Store.CreateOwner(ctx, record); err != nil {
		if !errors.Is(err, ErrConflict) {
			opts.Log.Error("Could not create owner bootstrap: " + err.Error())
			return 1
		}
		// A concurrent bootstrap may have created the record first.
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
	if report.Reason != "" {
		fmt.Fprintf(out, "Reason: %s\n", report.Reason)
	}
}

type ownerState struct {
	owner        *Record
	households   []Household
	contributors map[string][]map[string]any
}

func loadState(ctx context.Context, store Store, householdID string) (ownerState, error) {
	ownerRecord, err := store.GetOwner(ctx)
	if err != nil {
		return ownerState{}, err
	}
	households, err := store.ListHouseholds(ctx)
	if err != nil {
		return ownerState{}, err
	}
	state := ownerState{owner: ownerRecord, households: households, contributors: map[string][]map[string]any{}}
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
	if state.owner != nil {
		report.OwnerStatus = state.owner.Status
		report.IdentityProvider = state.owner.IdentityProvider
		report.UserID = state.owner.UserID
		report.HouseholdID = state.owner.HouseholdID
		report.CanInitializeHousehold = state.owner.Status == StatusPending && len(state.households) == 0
	}
	contributors := state.contributors
	if state.owner != nil && state.owner.HouseholdID != "" && contributors[state.owner.HouseholdID] == nil {
		loaded, err := opts.Store.ListContributors(ctx, state.owner.HouseholdID)
		if err != nil {
			return report, err
		}
		contributors = map[string][]map[string]any{state.owner.HouseholdID: loaded}
	}
	matchingOwners := 0
	for householdID, docs := range contributors {
		for _, doc := range docs {
			if !isActiveContributor(doc) || !isOwnerRole(doc) {
				continue
			}
			report.ActiveOwnerMemberships++
			if state.owner != nil &&
				state.owner.HouseholdID == householdID &&
				contributorMatchesIdentity(doc, state.owner.IdentityProvider, state.owner.UserID) {
				matchingOwners++
			}
		}
	}
	classifyStatus(&report, state, matchingOwners)
	return report, nil
}

func classifyStatus(report *StatusReport, state ownerState, matchingOwners int) {
	status, reason := resolveOwnerStatus(state, matchingOwners, report.ActiveOwnerMemberships)
	report.Status = status
	report.Reason = reason
	report.NeedsRepair = status == "pending" || status == "needs_repair"
}

func resolveOwnerStatus(state ownerState, matchingOwners, activeOwners int) (string, string) {
	if state.owner == nil {
		if len(state.households) == 0 {
			return "unconfigured", "no owner bootstrap record and no households"
		}
		return "needs_repair", "owner bootstrap record and household data are inconsistent"
	}
	switch state.owner.Status {
	case StatusPending:
		if len(state.households) == 0 {
			return "pending", "owner bootstrap is installed but has not been consumed"
		}
		return "needs_repair", "owner bootstrap record and household data are inconsistent"
	case StatusClaimed:
		return resolveClaimedStatus(state, matchingOwners, activeOwners)
	case StatusInitializing:
		return "needs_repair", "owner bootstrap is stuck in initializing state"
	default:
		return "needs_repair", "owner bootstrap record and household data are inconsistent"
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

func contributorIDFor(householdID string, id identity) string {
	return ids.UUID5(ids.NamespaceURL, "contributor|"+householdID+"|"+id.UserID)
}

func buildOwnerContributor(
	householdID string,
	existing map[string]any,
	id identity,
	now string,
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
	contributorID := contributorIDFor(householdID, id)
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
	if dryRun(opts) {
		return true
	}
	if opts.Yes {
		return true
	}
	opts.Log.Error("Refusing to " + action + " without explicit confirmation; re-run with --yes to apply (or --dry-run to inspect).")
	return false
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
	switch {
	case state.owner == nil:
		return repairWithoutRecord(ctx, opts, id, householdID, state)
	case state.owner.Status == StatusPending:
		return repairPendingRecord(ctx, opts, id, householdID, state)
	case state.owner.Status == StatusClaimed:
		return repairClaimedRecord(ctx, opts, id, householdID, state)
	default:
		return repairStuckRecord(ctx, opts, id, householdID, state)
	}
}

func repairWithoutRecord(ctx context.Context, opts Options, id identity, householdID string, state ownerState) int {
	if len(state.households) == 0 {
		if !requireYesForMutation(opts, "install an owner bootstrap") {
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
			fmt.Fprintf(opts.Out, "[dry-run] Would create pending owner bootstrap for %s/%s.\n", id.Provider, id.UserID)
			return 0
		}
		if err := opts.Store.CreateOwner(ctx, record); err != nil {
			return reportRepairError(opts, "create owner bootstrap", err)
		}
		return reportRepairSuccess(opts, "Installed pending owner bootstrap for "+id.Provider+"/"+id.UserID+".")
	}
	if householdID == "" {
		opts.Log.Error("Households exist without an owner bootstrap; provide --household <id> explicitly to repair.")
		return 1
	}
	contributors := state.contributors[householdID]
	if err := ensureNoConflictingOwner(opts, contributors, id); err != nil {
		return 1
	}
	found, err := findMatchingContributor(contributors, id)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	ownerDoc := firstActiveOwnerMatching(contributors, id)
	if found != nil && ownerDoc != nil {
		// Active owner already exists; link a claimed record to it.
		if !requireYesForMutation(opts, "create the claimed owner record") {
			return 1
		}
		contributorID, _ := found["id"].(string)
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
		if dryRun(opts) {
			fmt.Fprintf(opts.Out, "[dry-run] Would create claimed owner record for household %s contributor %s.\n", householdID, contributorID)
			return 0
		}
		if err := opts.Store.CreateOwner(ctx, record); err != nil {
			return reportRepairError(opts, "create claimed owner record", err)
		}
		return reportRepairSuccess(opts, "Linked owner bootstrap to existing Owner membership "+contributorID+" in household "+householdID+".")
	}
	return repairMembershipAndRecord(ctx, opts, id, state, householdID, nil, StatusClaimed)
}

func repairPendingRecord(ctx context.Context, opts Options, id identity, householdID string, state ownerState) int {
	record := *state.owner
	if !recordMatches(&record, id) && !opts.Replace {
		opts.Log.Error("Pending owner bootstrap belongs to a different identity; add --replace to explicitly replace it.")
		return 1
	}
	if len(state.households) == 0 {
		return repairPendingWithoutHouseholds(ctx, opts, id, record)
	}
	if householdID == "" {
		opts.Log.Error("Households exist while owner bootstrap is pending; provide --household <id> explicitly.")
		return 1
	}
	contributors := state.contributors[householdID]
	if err := ensureNoConflictingOwner(opts, contributors, id); err != nil {
		return 1
	}
	return repairMembershipAndRecord(ctx, opts, id, state, householdID, &record, StatusClaimed)
}

func repairPendingWithoutHouseholds(ctx context.Context, opts Options, id identity, record Record) int {
	if recordMatches(&record, id) {
		opts.Log.Success("Owner bootstrap is already pending for " + id.Provider + "/" + id.UserID + " (no changes).")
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
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would replace pending owner bootstrap %s/%s with %s/%s.\n",
			record.IdentityProvider, record.UserID, id.Provider, id.UserID)
		return 0
	}
	if err := opts.Store.ReplaceOwner(ctx, updated, StatusPending); err != nil {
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
		return resetClaimedWithoutHouseholds(ctx, opts, id, record, identityChanged)
	}
	targetHousehold, ok := resolveClaimedTargetHousehold(opts, record, householdID, state.households)
	if !ok {
		return 1
	}
	contributors, ok := loadHouseholdContributors(ctx, opts, state, targetHousehold)
	if !ok {
		return 1
	}
	if err := ensureNoConflictingOwner(opts, contributors, id); err != nil {
		return 1
	}
	found, ownerDoc, ok := resolveClaimedOwner(opts, contributors, id, householdID)
	if !ok {
		return 1
	}
	if found != nil && ownerDoc != nil {
		return updateClaimedRecordForExistingOwner(ctx, opts, record, id, targetHousehold, found, identityChanged)
	}
	return repairMembershipAndRecord(ctx, opts, id, state, targetHousehold, &record, StatusClaimed)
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

func resolveClaimedOwner(
	opts Options,
	contributors []map[string]any,
	id identity,
	householdID string,
) (map[string]any, map[string]any, bool) {
	found, err := findMatchingContributor(contributors, id)
	if err != nil {
		opts.Log.Error(err.Error())
		return nil, nil, false
	}
	ownerDoc := firstActiveOwnerMatching(contributors, id)
	if ownerDoc == nil && householdID == "" {
		opts.Log.Error("Owner household has no active Owner membership for the configured identity; provide --household <id> explicitly to restore it.")
		return nil, nil, false
	}
	return found, ownerDoc, true
}

func updateClaimedRecordForExistingOwner(
	ctx context.Context,
	opts Options,
	record Record,
	id identity,
	targetHousehold string,
	found map[string]any,
	identityChanged bool,
) int {
	contributorID, _ := found["id"].(string)
	if !identityChanged && record.HouseholdID == targetHousehold && record.ContributorID == contributorID {
		opts.Log.Success("Owner bootstrap already matches active Owner membership " + contributorID + " in household " + targetHousehold + " (no changes).")
		return 0
	}
	if !requireYesForMutation(opts, "update the claimed owner record") {
		return 1
	}
	updated := buildClaimedRecord(record, id, targetHousehold, contributorID, timestamp(opts))
	if identityChanged {
		updated.CreatedAt = timestamp(opts)
		updated.ClaimedAt = updated.UpdatedAt
	}
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would update claimed owner record to household %s contributor %s for %s/%s.\n",
			targetHousehold, contributorID, id.Provider, id.UserID)
		return 0
	}
	if err := opts.Store.ReplaceOwner(ctx, updated, StatusClaimed); err != nil {
		return reportRepairError(opts, "update claimed owner record", err)
	}
	return reportRepairSuccess(opts, "Updated claimed owner record for household "+targetHousehold+".")
}

func resetClaimedWithoutHouseholds(ctx context.Context, opts Options, id identity, record Record, identityChanged bool) int {
	if !identityChanged {
		// Reconciling a claimed record with no household back to pending is a state repair.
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
	if identityChanged {
		updated.CreatedAt = now
	}
	if dryRun(opts) {
		fmt.Fprintf(opts.Out, "[dry-run] Would reset claimed owner bootstrap without households to pending for %s/%s.\n", id.Provider, id.UserID)
		return 0
	}
	if err := opts.Store.ReplaceOwner(ctx, updated, StatusClaimed); err != nil {
		return reportRepairError(opts, "reset claimed owner bootstrap", err)
	}
	return reportRepairSuccess(opts, "Reset claimed owner bootstrap to pending for "+id.Provider+"/"+id.UserID+".")
}

func repairStuckRecord(ctx context.Context, opts Options, id identity, householdID string, state ownerState) int {
	_ = ctx
	_ = householdID
	_ = state
	opts.Log.Error("Owner bootstrap is in an unsupported state (" + stateName(state.owner) + "); inspect the record and repair it explicitly before retrying.")
	return 1
}

func stateName(record *Record) string {
	if record == nil {
		return "absent"
	}
	return record.Status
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

func repairMembershipAndRecord(
	ctx context.Context,
	opts Options,
	id identity,
	state ownerState,
	householdID string,
	previousRecord *Record,
	newStatus string,
) int {
	contributors := state.contributors[householdID]
	if contributors == nil {
		loaded, err := opts.Store.ListContributors(ctx, householdID)
		if err != nil {
			opts.Log.Error("Could not load contributors: " + err.Error())
			return 1
		}
		contributors = loaded
	}
	if err := ensureNoConflictingOwner(opts, contributors, id); err != nil {
		return 1
	}
	found, err := selectRepairContributor(contributors, id)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	now := timestamp(opts)
	contributorDoc, contributorID := buildOwnerContributor(householdID, found, id, now)
	existingOwnerDoc := firstActiveOwnerMatching(contributors, id)
	if existingOwnerDoc != nil {
		contributorID, _ = existingOwnerDoc["id"].(string)
		contributorDoc = nil
	}
	if !requireYesForMutation(opts, "restore Owner membership for household "+householdID) {
		return 1
	}
	if dryRun(opts) {
		if contributorDoc != nil {
			fmt.Fprintf(opts.Out, "[dry-run] Would upsert Owner contributor %s for %s/%s in household %s.\n",
				contributorID, id.Provider, id.UserID, householdID)
		}
		fmt.Fprintf(opts.Out, "[dry-run] Would set owner bootstrap to %s for household %s contributor %s.\n",
			newStatus, householdID, contributorID)
		return 0
	}
	if contributorDoc != nil {
		if err := opts.Store.UpsertContributor(ctx, householdID, contributorDoc); err != nil {
			opts.Log.Error("Could not upsert Owner contributor: " + err.Error())
			return 1
		}
	}
	record := Record{
		ID:               OwnerDocumentID,
		IdentityProvider: id.Provider,
		UserID:           id.UserID,
		Status:           newStatus,
		HouseholdID:      householdID,
		ContributorID:    contributorID,
		SchemaVersion:    1,
		CreatedAt:        now,
		UpdatedAt:        now,
	}
	if newStatus == StatusClaimed {
		record.ClaimedAt = now
	}
	if previousRecord != nil {
		record.SchemaVersion = previousRecord.SchemaVersion
		if record.SchemaVersion == 0 {
			record.SchemaVersion = 1
		}
		record.CreatedAt = previousRecord.CreatedAt
		if record.CreatedAt == "" {
			record.CreatedAt = now
		}
		if err := opts.Store.ReplaceOwner(ctx, record, previousRecord.Status); err != nil {
			return reportRepairError(opts, "update owner bootstrap", err)
		}
		return reportRepairSuccess(opts, "Restored Owner membership "+contributorID+" and updated owner bootstrap for household "+householdID+".")
	}
	if err := opts.Store.CreateOwner(ctx, record); err != nil {
		return reportRepairError(opts, "create claimed owner bootstrap", err)
	}
	return reportRepairSuccess(opts, "Restored Owner membership "+contributorID+" and recorded owner bootstrap for household "+householdID+".")
}

func buildClaimedRecord(existing Record, id identity, householdID, contributorID, now string) Record {
	createdAt := existing.CreatedAt
	if createdAt == "" {
		createdAt = now
	}
	return Record{
		ID:               OwnerDocumentID,
		IdentityProvider: id.Provider,
		UserID:           id.UserID,
		Status:           StatusClaimed,
		HouseholdID:      householdID,
		ContributorID:    contributorID,
		SchemaVersion:    existing.SchemaVersion,
		CreatedAt:        createdAt,
		ClaimedAt:        now,
		UpdatedAt:        now,
	}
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
