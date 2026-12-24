using System.Globalization;
using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed record OwnerInitializationStart(
    bool Started,
    int StatusCode = 200,
    string Message = "");

/// <summary>
/// Resolves the operator-provisioned initial-owner bootstrap record stored in
/// the dedicated Cosmos <c>instance</c> container. The bootstrap grants only a
/// one-time setup capability for the first household and is consumed
/// atomically before any write occurs.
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
        var owner = await FindAsync(cancellationToken);
        if (owner is null || !MatchesIdentity(owner, principal))
            return new OwnerInitializationStart(false, 403, "Forbidden");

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

        var updated = ClonePendingInitialization(owner);
        var swapped = await store.TryReplaceIfFieldEqualsAsync(
            InstanceEntity,
            updated,
            StatusField,
            PendingStatus,
            OwnerDocumentId,
            cancellationToken);
        return swapped
            ? new OwnerInitializationStart(true)
            : new OwnerInitializationStart(false, 409, "Owner initialization is already in progress");
    }

    public async Task<bool> CompleteInitializationAsync(
        string householdId,
        string contributorId,
        CancellationToken cancellationToken)
    {
        var owner = await FindAsync(cancellationToken);
        if (owner is null
            || !string.Equals(ReadString(owner, StatusField), InitializingStatus, StringComparison.Ordinal))
        {
            return false;
        }
        var updated = (JObject)owner.DeepClone();
        var now = UtcNowString();
        updated[StatusField] = ClaimedStatus;
        updated[HouseholdIdField] = householdId;
        updated[ContributorIdField] = contributorId;
        updated["claimedAt"] = now;
        updated[UpdatedAtField] = now;
        return await store.TryReplaceIfFieldEqualsAsync(
            InstanceEntity,
            updated,
            StatusField,
            InitializingStatus,
            OwnerDocumentId,
            cancellationToken);
    }

    public async Task<bool> RollbackInitializationAsync(CancellationToken cancellationToken)
    {
        var owner = await FindAsync(cancellationToken);
        if (owner is null
            || !string.Equals(ReadString(owner, StatusField), InitializingStatus, StringComparison.Ordinal))
        {
            return false;
        }
        var updated = (JObject)owner.DeepClone();
        updated[StatusField] = PendingStatus;
        updated[UpdatedAtField] = UtcNowString();
        updated.Remove(HouseholdIdField);
        updated.Remove(ContributorIdField);
        updated.Remove("claimedAt");
        return await store.TryReplaceIfFieldEqualsAsync(
            InstanceEntity,
            updated,
            StatusField,
            InitializingStatus,
            OwnerDocumentId,
            cancellationToken);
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

    private static JObject ClonePendingInitialization(JObject owner)
    {
        var updated = (JObject)owner.DeepClone();
        updated[StatusField] = InitializingStatus;
        updated[UpdatedAtField] = UtcNowString();
        updated.Remove(HouseholdIdField);
        updated.Remove(ContributorIdField);
        updated.Remove("claimedAt");
        return updated;
    }

    private static string? ReadString(JObject document, string property) =>
        document[property]?.Type == JTokenType.String
            ? document[property]!.Value<string>()
            : null;

    private static string UtcNowString() =>
        DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'", CultureInfo.InvariantCulture);
}
