using System.Globalization;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed record OwnerInitializationStart(
    bool Started,
    int StatusCode = 200,
    string Message = "",
    string? ClaimToken = null,
    string? OwnerVersion = null);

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
    private const string SetupClaimMode = "setup";
    private const string HouseholdIdField = "householdId";
    private const string ContributorIdField = "contributorId";
    private const string UpdatedAtField = "updatedAt";

    public Task<JObject?> FindAsync(CancellationToken cancellationToken) =>
        store.FindAsync(InstanceEntity, OwnerDocumentId, OwnerDocumentId, cancellationToken);

    public async Task<bool> HasAnyHouseholdAsync(CancellationToken cancellationToken) =>
        (await store.ListAsync(
            "households",
            new Dictionary<string, string>(),
            cancellationToken)).Count > 0;

    public async Task<bool> CanInitializeHouseholdAsync(
        AuthenticatedPrincipal principal,
        CancellationToken cancellationToken)
    {
        var owner = await FindAsync(cancellationToken);
        if (owner is null
            || !string.Equals(ReadString(owner, StatusField), PendingStatus, StringComparison.Ordinal)
            || !MatchesIdentity(owner, principal))
        {
            return false;
        }
        return !await HasAnyHouseholdAsync(cancellationToken);
    }

    public async Task<OwnerInitializationStart> TryStartInitializationAsync(
        AuthenticatedPrincipal principal,
        CancellationToken cancellationToken)
    {
        var versioned = await store.FindVersionedAsync(
            InstanceEntity,
            OwnerDocumentId,
            OwnerDocumentId,
            cancellationToken);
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
                    : "Owner initialization is not pending");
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

        var replaced = await store.ReplaceIfVersionAsync(
            InstanceEntity,
            updated,
            versioned.Version,
            cancellationToken);
        if (replaced is null)
        {
            return new OwnerInitializationStart(
                false,
                409,
                "Owner initialization is already in progress or the owner record changed");
        }
        return new OwnerInitializationStart(
            true,
            ClaimToken: claimToken,
            OwnerVersion: replaced.Version);
    }

    public async Task<bool> CompleteInitializationAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        string householdId,
        string contributorId,
        CancellationToken cancellationToken)
    {
        var current = await FindFencedInitializationAsync(principal, start, cancellationToken);
        if (current is null)
            return false;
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
        var replaced = await store.ReplaceIfVersionAsync(
            InstanceEntity,
            updated,
            start.OwnerVersion!,
            cancellationToken);
        return replaced is not null;
    }

    public async Task<bool> RollbackInitializationAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        CancellationToken cancellationToken)
    {
        var current = await FindFencedInitializationAsync(principal, start, cancellationToken);
        if (current is null)
            return false;
        var updated = (JObject)current.Document.DeepClone();
        updated[StatusField] = PendingStatus;
        updated[UpdatedAtField] = UtcNowString();
        updated.Remove(ClaimTokenField);
        updated.Remove(ClaimStartedAtField);
        updated.Remove(ClaimModeField);
        updated.Remove(HouseholdIdField);
        updated.Remove(ContributorIdField);
        updated.Remove("claimedAt");
        var replaced = await store.ReplaceIfVersionAsync(
            InstanceEntity,
            updated,
            start.OwnerVersion!,
            cancellationToken);
        return replaced is not null;
    }

    private async Task<BffVersionedDocument?> FindFencedInitializationAsync(
        AuthenticatedPrincipal principal,
        OwnerInitializationStart start,
        CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(start.ClaimToken)
            || string.IsNullOrWhiteSpace(start.OwnerVersion))
        {
            return null;
        }
        var current = await store.FindVersionedAsync(
            InstanceEntity,
            OwnerDocumentId,
            OwnerDocumentId,
            cancellationToken);
        if (current is null
            || !string.Equals(current.Version, start.OwnerVersion, StringComparison.Ordinal)
            || !string.Equals(ReadString(current.Document, StatusField), InitializingStatus, StringComparison.Ordinal)
            || !string.Equals(ReadString(current.Document, ClaimTokenField), start.ClaimToken, StringComparison.Ordinal)
            || !MatchesIdentity(current.Document, principal))
        {
            return null;
        }
        return current;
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
        document[property]?.Type == JTokenType.String
            ? document[property]!.Value<string>()
            : null;

    private static string UtcNowString() =>
        DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'", CultureInfo.InvariantCulture);
}
