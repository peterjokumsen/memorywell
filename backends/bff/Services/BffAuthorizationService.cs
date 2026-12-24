using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed record BffAccessDecision(
    bool Allowed,
    int StatusCode = 200,
    string Message = "",
    MemoryWellRole? Role = null)
{
    public static BffAccessDecision Allow(MemoryWellRole? role) => new(true, Role: role);

    public static BffAccessDecision Unauthorized() => new(false, 401, "Unauthorized");

    public static BffAccessDecision Forbidden() => new(false, 403, "Forbidden");
}

/// <summary>
/// Server-side authorization for BFF CRUD. Domain roles come exclusively from
/// active Cosmos contributor memberships matched to the verified principal
/// userId (and recorded identity provider); role or scope claims from the edge
/// principal are never consulted. The backend resolves the target household
/// from the query or document and fails closed when scope or membership is
/// missing or ambiguous.
/// </summary>
public sealed class BffAuthorizationService(IBffCosmosStore store)
{
    private const string ContributorsEntity = "contributors";
    private const string ChroniclesEntity = "chronicles";
    private const string HouseholdsEntity = "households";
    private const string HouseholdIdField = "householdId";
    private const string ChronicleIdField = "chronicleId";
    private const string UserIdField = "userId";
    private const string IdentityProviderField = "identityProvider";

    public async Task<BffAccessDecision> AuthorizeAsync(
        AuthenticatedPrincipal? principal,
        string entity,
        string method,
        string? householdId,
        JObject? document,
        CancellationToken cancellationToken,
        string? chronicleId = null)
    {
        if (principal is null)
            return BffAccessDecision.Unauthorized();

        var (targetHouseholdId, validScope) = await ResolveTargetHouseholdAsync(
            entity,
            householdId,
            document,
            chronicleId,
            cancellationToken);
        if (!validScope || string.IsNullOrWhiteSpace(targetHouseholdId))
            return BffAccessDecision.Forbidden();

        var membership = await FindMembershipAsync(principal, targetHouseholdId, cancellationToken);
        if (membership is null)
            return BffAccessDecision.Forbidden();

        var role = membership.Role;
        var read = method == "GET";
        if (!IsOperationAllowed(entity, read, role))
            return BffAccessDecision.Forbidden();

        if (entity == "memories"
            && !await IsMemoryOperationAllowedAsync(
                role,
                read,
                targetHouseholdId,
                membership,
                document,
                cancellationToken))
        {
            return BffAccessDecision.Forbidden();
        }

        return BffAccessDecision.Allow(role);
    }

    public async Task<bool> CanReadDocumentAsync(
        AuthenticatedPrincipal? principal,
        string entity,
        JObject document,
        CancellationToken cancellationToken)
    {
        var decision = await AuthorizeAsync(principal, entity, "GET", null, document, cancellationToken);
        return decision.Allowed;
    }

    public async Task<IReadOnlyList<BffMembership>> ResolveMembershipsAsync(
        AuthenticatedPrincipal principal,
        CancellationToken cancellationToken)
    {
        var contributors = await store.ListAsync(
            ContributorsEntity,
            new Dictionary<string, string> { [UserIdField] = principal.UserId },
            cancellationToken);
        var matches = contributors
            .Where(contributor => IsActiveContributor(principal, contributor))
            .Select(contributor => TryBuildMembership(contributor))
            .Where(membership => membership is not null)
            .Select(membership => membership!)
            .GroupBy(membership => membership.HouseholdId, StringComparer.Ordinal);
        var resolved = new List<BffMembership>();
        foreach (var group in matches)
        {
            var unique = group.DistinctBy(membership => membership.ContributorId).ToArray();
            if (unique.Length == 1)
                resolved.Add(unique[0]);
        }
        return resolved.OrderBy(membership => membership.HouseholdId, StringComparer.Ordinal).ToArray();
    }

    public async Task<BffMembership?> FindMembershipAsync(
        AuthenticatedPrincipal principal,
        string? householdId,
        CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(householdId))
            return null;

        var contributors = await store.ListAsync(
            ContributorsEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken);
        var matches = contributors
            .Where(contributor => IsActiveContributor(principal, contributor))
            .Select(TryBuildMembership)
            .Where(membership => membership is not null)
            .Select(membership => membership!)
            .DistinctBy(membership => membership.ContributorId)
            .ToArray();
        return matches.Length == 1 ? matches[0] : null;
    }

    public async Task<string?> ResolveHouseholdIdForQueryAsync(
        string? householdId,
        string? chronicleId,
        CancellationToken cancellationToken)
    {
        if (!string.IsNullOrWhiteSpace(householdId))
            return householdId;
        if (string.IsNullOrWhiteSpace(chronicleId))
            return null;
        var chronicle = await store.FindAsync(ChroniclesEntity, chronicleId, null, cancellationToken);
        return chronicle?[HouseholdIdField]?.Value<string>();
    }

    private async Task<(string? HouseholdId, bool Valid)> ResolveTargetHouseholdAsync(
        string entity,
        string? householdId,
        JObject? document,
        string? chronicleId,
        CancellationToken cancellationToken)
    {
        var resolvedChronicleId = !string.IsNullOrWhiteSpace(chronicleId)
            ? chronicleId
            : document?[ChronicleIdField]?.Value<string>();
        var resolvedHouseholdId = !string.IsNullOrWhiteSpace(householdId)
            ? householdId
            : document?[HouseholdIdField]?.Value<string>();
        if (entity == HouseholdsEntity && string.IsNullOrWhiteSpace(resolvedHouseholdId))
            resolvedHouseholdId = document?["id"]?.Value<string>();

        if (string.IsNullOrWhiteSpace(resolvedChronicleId))
            return (resolvedHouseholdId, true);

        var chronicle = await store.FindAsync(
            ChroniclesEntity,
            resolvedChronicleId,
            null,
            cancellationToken);
        if (chronicle is null || IsDeleted(chronicle))
            return (null, false);
        var chronicleHouseholdId = chronicle[HouseholdIdField]?.Value<string>();
        if (string.IsNullOrWhiteSpace(chronicleHouseholdId))
            return (null, false);
        if (string.IsNullOrWhiteSpace(resolvedHouseholdId))
            return (chronicleHouseholdId, true);
        return string.Equals(resolvedHouseholdId, chronicleHouseholdId, StringComparison.Ordinal)
            ? (resolvedHouseholdId, true)
            : (null, false);
    }

    private static bool IsOperationAllowed(string entity, bool read, MemoryWellRole role)
    {
        if (entity == "flags")
            return role == MemoryWellRole.Owner;

        if (read)
            return role is MemoryWellRole.Owner or MemoryWellRole.FullContributor or MemoryWellRole.Observer;

        return entity switch
        {
            HouseholdsEntity or ChroniclesEntity or ContributorsEntity or "invites" =>
                role == MemoryWellRole.Owner,
            "memories" or "transcripts" or "prompts" or "aliasHistory" or "uploads" =>
                role is MemoryWellRole.Owner or MemoryWellRole.FullContributor,
            _ => false,
        };
    }

    private async Task<bool> IsMemoryOperationAllowedAsync(
        MemoryWellRole role,
        bool read,
        string? targetHouseholdId,
        BffMembership membership,
        JObject? document,
        CancellationToken cancellationToken)
    {
        if (document is null)
            return true;

        var contributorId = document["contributorId"]?.Value<string>();
        var isAuthor = IsPrincipalContributor(contributorId, membership);
        if (!read)
            return role != MemoryWellRole.FullContributor || isAuthor;

        if (role is not (MemoryWellRole.Owner or MemoryWellRole.FullContributor or MemoryWellRole.Observer))
            return false;
        var authorIsOwner = isAuthor
            ? role == MemoryWellRole.Owner
            : await IsContributorOwnerAsync(targetHouseholdId, contributorId, cancellationToken);
        var isPrivate = document["isPrivate"]?.Value<bool>() ?? false;
        return MemoryVisibility.CanView(isPrivate, role, isAuthor, authorIsOwner);
    }

    private async Task<bool?> IsContributorOwnerAsync(
        string? targetHouseholdId,
        string? contributorId,
        CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(contributorId)
            || string.IsNullOrWhiteSpace(targetHouseholdId))
        {
            return null;
        }
        var author = await FindContributorAsync(targetHouseholdId, contributorId, cancellationToken);
        if (author is null)
            return null;
        return MemoryWellRoleExtensions.Parse(author["role"]?.Value<string>()) == MemoryWellRole.Owner;
    }

    private async Task<JObject?> FindContributorAsync(
        string householdId,
        string contributorId,
        CancellationToken cancellationToken)
    {
        var contributors = await store.ListAsync(
            ContributorsEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken);
        return contributors.FirstOrDefault(candidate =>
            IsDeleted(candidate)
                ? false
                : contributorId.Equals(candidate["id"]?.Value<string>(), StringComparison.OrdinalIgnoreCase)
                    || contributorId.Equals(candidate[UserIdField]?.Value<string>(), StringComparison.OrdinalIgnoreCase));
    }

    private static bool IsPrincipalContributor(string? contributorId, BffMembership membership)
    {
        if (string.IsNullOrWhiteSpace(contributorId))
            return false;
        return contributorId.Equals(membership.ContributorId, StringComparison.OrdinalIgnoreCase)
            || contributorId.Equals(membership.UserId, StringComparison.Ordinal);
    }

    private static bool IsActiveContributor(AuthenticatedPrincipal principal, JObject contributor)
    {
        if (IsDeleted(contributor))
            return false;
        var userId = contributor[UserIdField]?.Value<string>();
        if (string.IsNullOrWhiteSpace(userId)
            || !userId.Equals(principal.UserId, StringComparison.Ordinal))
        {
            return false;
        }
        var provider = contributor[IdentityProviderField]?.Value<string>();
        return string.IsNullOrWhiteSpace(provider)
            || provider.Equals(principal.IdentityProvider, StringComparison.OrdinalIgnoreCase);
    }

    private static BffMembership? TryBuildMembership(JObject contributor)
    {
        var householdId = contributor[HouseholdIdField]?.Value<string>();
        var contributorId = contributor["id"]?.Value<string>();
        var userId = contributor[UserIdField]?.Value<string>();
        var role = MemoryWellRoleExtensions.Parse(contributor["role"]?.Value<string>());
        if (string.IsNullOrWhiteSpace(householdId)
            || string.IsNullOrWhiteSpace(contributorId)
            || string.IsNullOrWhiteSpace(userId)
            || role is null)
        {
            return null;
        }
        return new BffMembership(householdId, contributorId, userId, role.Value);
    }

    private static bool IsDeleted(JObject document) =>
        document["isDeleted"]?.Value<bool>() == true
        || !string.IsNullOrWhiteSpace(document["deletedAt"]?.Value<string>());
}
