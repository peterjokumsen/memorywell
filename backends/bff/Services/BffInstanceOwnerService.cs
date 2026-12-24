using System.Globalization;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed record OwnerInitializationStart(
    bool Started,
    int StatusCode = 200,
    string Message = "",
    string? ClaimToken = null,
    string? OwnerVersion = null
);

public enum OwnerInitializationStatus
{
    Active,
    Completed,
    RolledBack,
    ClaimLost,
    Uncertain,
}

/// <summary>
/// Resolves the operator-provisioned initial-owner bootstrap record stored in
/// the dedicated Cosmos <c>instance</c> container. The bootstrap grants only a
/// one-time setup capability for the first household and is consumed using
/// version- and claim-token-fenced conditional replacements so stale or
/// concurrent operations cannot overwrite a changed identity or record.
/// </summary>
public sealed class BffInstanceOwnerService(IBffCosmosStore store)
{
    public const string InstanceEntity = "instance";
    public const string OwnerDocumentId = "owner";
    public const string PendingStatus = "pending";
    public const string InitializingStatus = "initializing";
    public const string ClaimedStatus = "claimed";
    private const string StatusField = "status";
    private const string IdentityProviderField = "identityProvider";
    private const string UserIdField = "userId";
    private const string ClaimTokenField = "claimToken";
    private const string ClaimStartedAtField = "claimStartedAt";
    private const string ClaimModeField = "claimMode";
    private const string LastOperationTokenField = "lastOperationToken";
    private const string SetupClaimMode = "setup";
    private const string HouseholdIdField = "householdId";
    private const string ContributorIdField = "contributorId";
    private const string UpdatedAtField = "updatedAt";

    public Task<JObject?> FindAsync(CancellationToken cancellationToken) =>
        store.FindAsync(InstanceEntity, OwnerDocumentId, OwnerDocumentId, cancellationToken);

    public async Task<bool> HasAnyHouseholdAsync(CancellationToken cancellationToken) =>
        (
            await store.ListAsync("households", new Dictionary<string, string>(), cancellationToken)
        ).Count > 0;

    public async Task<bool> CanInitializeHouseholdAsync(
        AuthenticatedPrincipal principal,
        CancellationToken cancellationToken
    )
    {
        var owner = await FindAsync(cancellationToken);
        if (
            owner is null
            || !string.Equals(
                ReadString(owner, StatusField),
                PendingStatus,
                StringComparison.Ordinal
            )
            || !MatchesIdentity(owner, principal)
        )
        {
            return false;
        }
        return !await HasAnyHouseholdAsync(cancellationToken);
    }

    public async Task<OwnerInitializationStart> TryStartInitializationAsync(
        AuthenticatedPrincipal principal,
        CancellationToken cancellationToken
    )
    {
        var versioned = await store.FindVersionedAsync(
            InstanceEntity,
            OwnerDocumentId,
            OwnerDocumentId,
            cancellationToken
        );
        if (versioned is null || !MatchesIdentity(versioned.Document, principal))
            return new OwnerInitializationStart(false, 403, "Forbidden");
        var owner = versioned.Document;

        var status = ReadString(owner, StatusField);
        if (!string.Equals(status, PendingStatus, StringComparison.Ordinal))
        {
            return new OwnerInitializationStart(
                false,
                409,
                status == InitializingStatus
                    ? "Owner initialization is already in progress"
                    : "Owner initialization is not pending"
            );
        }
        if (await HasAnyHouseholdAsync(cancellationToken))
            return new OwnerInitializationStart(false, 409, "Household already initialized");

        var claimToken = Guid.NewGuid().ToString("N");
        var now = UtcNowString();
        var updated = (JObject)owner.DeepClone();
        updated[StatusField] = InitializingStatus;
        updated[ClaimTokenField] = claimToken;
        updated[ClaimStartedAtField] = now;
        updated[ClaimModeField] = SetupClaimMode;
        updated[UpdatedAtField] = now;
        updated.Remove(HouseholdIdField);
        updated.Remove(ContributorIdField);
        updated.Remove("claimedAt");
        updated.Remove(LastOperationTokenField);

        BffVersionedDocument? replaced;
        try
        {
            replaced = await store.ReplaceIfVersionAsync(
                InstanceEntity,
                updated,
                versioned.Version,
                cancellationToken
            );
        }
        catch (Exception)
        {
            replaced = await ReconcileStartAsync(principal, claimToken);
        }
        if (replaced is null)
        {
            return new OwnerInitializationStart(
                false,
                409,
                "Owner initialization is already in progress or the owner record changed"
            );
        }
        return new OwnerInitializationStart(
            true,
            ClaimToken: claimToken,
            OwnerVersion: replaced.Version
        );
    }

    private async Task<BffVersionedDocument?> ReconcileStartAsync(
        AuthenticatedPrincipal principal,
        string claimToken
    )
    {
        try
        {
            var current = await store.FindVersionedAsync(
                InstanceEntity,
                OwnerDocumentId,
                OwnerDocumentId,
                CancellationToken.None
            );
            if (
                current is null
                || !string.Equals(
                    ReadString(current.Document, StatusField),
                    InitializingStatus,
                    StringComparison.Ordinal
                )
                || !string.Equals(
                    ReadString(current.Document, ClaimTokenField),
                    claimToken,
                    StringComparison.Ordinal
                )
                || !MatchesIdentity(current.Document, principal)
            )
            {
                return null;
            }
            return current;
        }
        catch (Exception)
        {
            return null;
        }
    }

    public async Task<OwnerInitializationStatus> InspectClaimAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        string? householdId,
        string? contributorId,
        CancellationToken cancellationToken
    )
    {
        if (
            string.IsNullOrWhiteSpace(start.ClaimToken)
            || string.IsNullOrWhiteSpace(start.OwnerVersion)
        )
        {
            return OwnerInitializationStatus.ClaimLost;
        }
        BffVersionedDocument? current;
        try
        {
            current = await store.FindVersionedAsync(
                InstanceEntity,
                OwnerDocumentId,
                OwnerDocumentId,
                cancellationToken
            );
        }
        catch (Exception)
        {
            return OwnerInitializationStatus.Uncertain;
        }
        if (current is null)
            return OwnerInitializationStatus.ClaimLost;
        if (MatchesFencedClaim(current, principal, start))
            return OwnerInitializationStatus.Active;
        if (IsCommittedCompletion(current.Document, principal, start, householdId, contributorId))
            return OwnerInitializationStatus.Completed;
        return OwnerInitializationStatus.ClaimLost;
    }

    public async Task<OwnerInitializationStatus> TryCompleteInitializationAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        string householdId,
        string contributorId,
        CancellationToken cancellationToken
    )
    {
        if (
            string.IsNullOrWhiteSpace(start.ClaimToken)
            || string.IsNullOrWhiteSpace(start.OwnerVersion)
        )
        {
            return OwnerInitializationStatus.ClaimLost;
        }
        BffVersionedDocument? current;
        try
        {
            current = await store.FindVersionedAsync(
                InstanceEntity,
                OwnerDocumentId,
                OwnerDocumentId,
                cancellationToken
            );
        }
        catch (Exception)
        {
            return OwnerInitializationStatus.Uncertain;
        }
        if (current is null || !MatchesFencedClaim(current, principal, start))
            return await ReconcileCompletionAsync(principal, start, householdId, contributorId);

        var updated = (JObject)current.Document.DeepClone();
        var now = UtcNowString();
        updated[StatusField] = ClaimedStatus;
        updated[HouseholdIdField] = householdId;
        updated[ContributorIdField] = contributorId;
        updated["claimedAt"] = now;
        updated[UpdatedAtField] = now;
        updated.Remove(ClaimTokenField);
        updated.Remove(ClaimStartedAtField);
        updated.Remove(ClaimModeField);
        updated.Remove(LastOperationTokenField);
        try
        {
            var replaced = await store.ReplaceIfVersionAsync(
                InstanceEntity,
                updated,
                start.OwnerVersion,
                cancellationToken
            );
            if (replaced is not null)
                return OwnerInitializationStatus.Completed;
        }
        catch (Exception)
        {
            // A failed response may still have committed; always reconcile before compensating.
        }
        return await ReconcileCompletionAsync(principal, start, householdId, contributorId);
    }

    public async Task<bool> CompleteInitializationAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        string householdId,
        string contributorId,
        CancellationToken cancellationToken
    ) =>
        await TryCompleteInitializationAsync(
            principal,
            start,
            householdId,
            contributorId,
            cancellationToken
        ) == OwnerInitializationStatus.Completed;

    public async Task<OwnerInitializationStatus> TryRollbackInitializationAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        string? householdId,
        string? contributorId,
        CancellationToken cancellationToken
    )
    {
        if (
            string.IsNullOrWhiteSpace(start.ClaimToken)
            || string.IsNullOrWhiteSpace(start.OwnerVersion)
        )
        {
            return OwnerInitializationStatus.ClaimLost;
        }
        BffVersionedDocument? current;
        try
        {
            current = await store.FindVersionedAsync(
                InstanceEntity,
                OwnerDocumentId,
                OwnerDocumentId,
                cancellationToken
            );
        }
        catch (Exception)
        {
            return OwnerInitializationStatus.Uncertain;
        }
        if (current is null)
            return OwnerInitializationStatus.ClaimLost;
        if (IsCommittedCompletion(current.Document, principal, start, householdId, contributorId))
            return OwnerInitializationStatus.Completed;
        if (!MatchesFencedClaim(current, principal, start))
            return OwnerInitializationStatus.ClaimLost;

        var updated = (JObject)current.Document.DeepClone();
        updated[StatusField] = PendingStatus;
        updated[UpdatedAtField] = UtcNowString();
        updated.Remove(ClaimTokenField);
        updated.Remove(ClaimStartedAtField);
        updated.Remove(ClaimModeField);
        updated.Remove(HouseholdIdField);
        updated.Remove(ContributorIdField);
        updated.Remove("claimedAt");
        updated[LastOperationTokenField] = start.ClaimToken;
        try
        {
            var replaced = await store.ReplaceIfVersionAsync(
                InstanceEntity,
                updated,
                start.OwnerVersion,
                cancellationToken
            );
            if (replaced is not null)
                return OwnerInitializationStatus.RolledBack;
        }
        catch (Exception)
        {
            // Re-read below to distinguish a committed rollback from a lost claim.
        }
        return await ReconcileRollbackAsync(principal, start, householdId, contributorId);
    }

    public async Task<bool> RollbackInitializationAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        CancellationToken cancellationToken
    ) =>
        await TryRollbackInitializationAsync(principal, start, null, null, cancellationToken)
        == OwnerInitializationStatus.RolledBack;

    private async Task<OwnerInitializationStatus> ReconcileCompletionAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        string householdId,
        string contributorId
    )
    {
        BffVersionedDocument? current;
        try
        {
            current = await store.FindVersionedAsync(
                InstanceEntity,
                OwnerDocumentId,
                OwnerDocumentId,
                CancellationToken.None
            );
        }
        catch (Exception)
        {
            return OwnerInitializationStatus.Uncertain;
        }
        if (current is null)
            return OwnerInitializationStatus.ClaimLost;
        if (IsCommittedCompletion(current.Document, principal, start, householdId, contributorId))
            return OwnerInitializationStatus.Completed;
        if (MatchesFencedClaim(current, principal, start))
            return OwnerInitializationStatus.Active;
        return OwnerInitializationStatus.ClaimLost;
    }

    private async Task<OwnerInitializationStatus> ReconcileRollbackAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        string? householdId,
        string? contributorId
    )
    {
        BffVersionedDocument? current;
        try
        {
            current = await store.FindVersionedAsync(
                InstanceEntity,
                OwnerDocumentId,
                OwnerDocumentId,
                CancellationToken.None
            );
        }
        catch (Exception)
        {
            return OwnerInitializationStatus.Uncertain;
        }
        if (current is null)
            return OwnerInitializationStatus.ClaimLost;
        if (IsCommittedCompletion(current.Document, principal, start, householdId, contributorId))
            return OwnerInitializationStatus.Completed;
        if (MatchesFencedClaim(current, principal, start))
            return OwnerInitializationStatus.Active;
        if (
            string.Equals(
                ReadString(current.Document, StatusField),
                PendingStatus,
                StringComparison.Ordinal
            )
            && string.Equals(
                ReadString(current.Document, LastOperationTokenField),
                start.ClaimToken,
                StringComparison.Ordinal
            )
            && MatchesIdentity(current.Document, principal)
        )
        {
            return OwnerInitializationStatus.RolledBack;
        }
        return OwnerInitializationStatus.ClaimLost;
    }

    private static bool MatchesFencedClaim(
        BffVersionedDocument current,
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start
    ) =>
        !string.IsNullOrWhiteSpace(start.ClaimToken)
        && !string.IsNullOrWhiteSpace(start.OwnerVersion)
        && string.Equals(current.Version, start.OwnerVersion, StringComparison.Ordinal)
        && string.Equals(
            ReadString(current.Document, StatusField),
            InitializingStatus,
            StringComparison.Ordinal
        )
        && string.Equals(
            ReadString(current.Document, ClaimTokenField),
            start.ClaimToken,
            StringComparison.Ordinal
        )
        && MatchesIdentity(current.Document, principal);

    private static bool IsCommittedCompletion(
        JObject document,
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        string? householdId,
        string? contributorId
    )
    {
        if (
            string.IsNullOrWhiteSpace(start.ClaimToken)
            || string.IsNullOrWhiteSpace(start.OwnerVersion)
            || !string.Equals(
                ReadString(document, StatusField),
                ClaimedStatus,
                StringComparison.Ordinal
            )
            || !MatchesIdentity(document, principal)
        )
        {
            return false;
        }
        if (
            householdId is not null
            && !string.Equals(
                ReadString(document, HouseholdIdField),
                householdId,
                StringComparison.Ordinal
            )
        )
        {
            return false;
        }
        return contributorId is null
            || string.Equals(
                ReadString(document, ContributorIdField),
                contributorId,
                StringComparison.Ordinal
            );
    }

    public static bool MatchesIdentity(JObject owner, AuthenticatedPrincipal principal)
    {
        var userId = ReadString(owner, UserIdField);
        var provider = ReadString(owner, IdentityProviderField);
        return !string.IsNullOrWhiteSpace(userId)
            && !string.IsNullOrWhiteSpace(provider)
            && userId.Equals(principal.UserId, StringComparison.Ordinal)
            && provider.Equals(principal.IdentityProvider, StringComparison.OrdinalIgnoreCase);
    }

    private static string? ReadString(JObject document, string property) =>
        document[property]?.Type == JTokenType.String ? document[property]!.Value<string>() : null;

    private static string UtcNowString() =>
        DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'", CultureInfo.InvariantCulture);
}
