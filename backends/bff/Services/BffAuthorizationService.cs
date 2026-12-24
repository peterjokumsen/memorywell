using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed record BffAccessDecision(
    bool Allowed,
    int StatusCode = 200,
    string Message = "",
    MemoryWellRole? Role = null
)
{
    public static BffAccessDecision Allow(MemoryWellRole? role) => new(true, Role: role);

    public static BffAccessDecision Unauthorized() => new(false, 401, "Unauthorized");

    public static BffAccessDecision Forbidden() => new(false, 403, "Forbidden");
}

/// <summary>
/// Server-side authorization for BFF CRUD. Domain roles come exclusively from
/// active Cosmos contributor memberships matched to the verified principal
/// userId (and recorded identity provider); role or scope claims from the edge
/// principal are never consulted. Scope is derived from the authoritative
/// persisted document (or the validated submitted payload for creation), and
/// every caller-supplied query/path/body scope value must match it.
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

    private sealed record AuthorizedScope(string HouseholdId, string? ChronicleId);

    public async Task<BffAccessDecision> AuthorizeAsync(
        AuthenticatedPrincipal? principal,
        string entity,
        string method,
        string? householdId,
        JObject? document,
        CancellationToken cancellationToken,
        string? chronicleId = null
    )
    {
        if (principal is null)
            return BffAccessDecision.Unauthorized();

        var (scope, validScope) = await ResolveAuthoritativeScopeAsync(
            entity,
            householdId,
            chronicleId,
            document,
            cancellationToken
        );
        if (!validScope || scope is null)
            return BffAccessDecision.Forbidden();

        var membership = await FindMembershipAsync(principal, scope.HouseholdId, cancellationToken);
        if (membership is null)
            return BffAccessDecision.Forbidden();

        var role = membership.Role;
        var read = method == "GET";
        if (!IsOperationAllowed(entity, read, role))
            return BffAccessDecision.Forbidden();

        if (
            entity == "memories"
            && !await IsMemoryOperationAllowedAsync(
                role,
                read,
                scope.HouseholdId,
                membership,
                document,
                cancellationToken
            )
        )
        {
            return BffAccessDecision.Forbidden();
        }

        return BffAccessDecision.Allow(role);
    }

    public async Task<bool> CanReadDocumentAsync(
        AuthenticatedPrincipal? principal,
        string entity,
        JObject document,
        CancellationToken cancellationToken
    )
    {
        var decision = await AuthorizeAsync(
            principal,
            entity,
            "GET",
            null,
            document,
            cancellationToken
        );
        return decision.Allowed;
    }

    public async Task<IReadOnlyList<BffMembership>> ResolveMembershipsAsync(
        AuthenticatedPrincipal principal,
        CancellationToken cancellationToken
    )
    {
        var contributors = await store.ListAsync(
            ContributorsEntity,
            new Dictionary<string, string> { [UserIdField] = principal.UserId },
            cancellationToken
        );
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
        return resolved
            .OrderBy(membership => membership.HouseholdId, StringComparer.Ordinal)
            .ToArray();
    }

    public async Task<BffMembership?> FindMembershipAsync(
        AuthenticatedPrincipal principal,
        string? householdId,
        CancellationToken cancellationToken
    )
    {
        if (string.IsNullOrWhiteSpace(householdId))
            return null;

        var contributors = await store.ListAsync(
            ContributorsEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken
        );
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
        CancellationToken cancellationToken
    )
    {
        if (!string.IsNullOrWhiteSpace(householdId))
            return householdId;
        if (string.IsNullOrWhiteSpace(chronicleId))
            return null;
        var chronicle = await store.FindAsync(
            ChroniclesEntity,
            chronicleId,
            null,
            cancellationToken
        );
        return chronicle?[HouseholdIdField]?.Value<string>();
    }

    private async Task<(AuthorizedScope? Scope, bool Valid)> ResolveAuthoritativeScopeAsync(
        string entity,
        string? requestedHouseholdId,
        string? requestedChronicleId,
        JObject? document,
        CancellationToken cancellationToken
    )
    {
        if (document is null)
        {
            return await ResolveScopeFromRequestedIdsAsync(
                entity,
                requestedHouseholdId,
                requestedChronicleId,
                cancellationToken
            );
        }

        var documentHouseholdId = ReadString(document, HouseholdIdField);
        var documentChronicleId = ReadString(document, ChronicleIdField);
        var documentId = ReadString(document, "id");
        if (!HasAuthoritativeScope(entity, documentHouseholdId, documentChronicleId, documentId))
        {
            // A submitted mutation body for a missing item may omit scope when the
            // caller supplied a query scope. Persisted documents always carry id
            // and never fall back to caller scope.
            return await ResolveSubmittedScopeAsync(
                entity,
                documentId,
                requestedHouseholdId,
                requestedChronicleId,
                cancellationToken
            );
        }

        return entity switch
        {
            HouseholdsEntity => ResolveHouseholdDocumentScope(
                documentHouseholdId,
                documentId,
                requestedHouseholdId,
                requestedChronicleId
            ),
            ChroniclesEntity => ResolveChronicleDocumentScope(
                documentHouseholdId,
                documentId,
                documentChronicleId,
                requestedHouseholdId,
                requestedChronicleId
            ),
            _ => await ResolveChildDocumentScopeAsync(
                documentHouseholdId,
                documentChronicleId,
                requestedHouseholdId,
                requestedChronicleId,
                cancellationToken
            ),
        };
    }

    private static bool HasAuthoritativeScope(
        string entity,
        string? documentHouseholdId,
        string? documentChronicleId,
        string? documentId
    ) =>
        !string.IsNullOrWhiteSpace(documentHouseholdId)
        || !string.IsNullOrWhiteSpace(documentChronicleId)
        || (entity == HouseholdsEntity && !string.IsNullOrWhiteSpace(documentId));

    private async Task<(AuthorizedScope? Scope, bool Valid)> ResolveSubmittedScopeAsync(
        string entity,
        string? documentId,
        string? requestedHouseholdId,
        string? requestedChronicleId,
        CancellationToken cancellationToken
    )
    {
        if (documentId is not null)
            return (null, false);
        return await ResolveScopeFromRequestedIdsAsync(
            entity,
            requestedHouseholdId,
            requestedChronicleId,
            cancellationToken
        );
    }

    private static (AuthorizedScope? Scope, bool Valid) ResolveHouseholdDocumentScope(
        string? documentHouseholdId,
        string? documentId,
        string? requestedHouseholdId,
        string? requestedChronicleId
    )
    {
        var householdScopeId = documentId ?? documentHouseholdId;
        if (
            string.IsNullOrWhiteSpace(householdScopeId)
            || !ScopeValueMatches(householdScopeId, requestedHouseholdId)
            || !NonEmptyValueAllowed(requestedChronicleId)
        )
        {
            return (null, false);
        }
        return (new AuthorizedScope(householdScopeId, null), true);
    }

    private static (AuthorizedScope? Scope, bool Valid) ResolveChronicleDocumentScope(
        string? documentHouseholdId,
        string? documentId,
        string? documentChronicleId,
        string? requestedHouseholdId,
        string? requestedChronicleId
    )
    {
        if (
            string.IsNullOrWhiteSpace(documentHouseholdId)
            || !ScopeValueMatches(documentHouseholdId, requestedHouseholdId)
            || !ScopeValueMatches(documentId ?? documentChronicleId, requestedChronicleId)
        )
        {
            return (null, false);
        }
        return (new AuthorizedScope(documentHouseholdId, null), true);
    }

    private async Task<(AuthorizedScope? Scope, bool Valid)> ResolveChildDocumentScopeAsync(
        string? documentHouseholdId,
        string? documentChronicleId,
        string? requestedHouseholdId,
        string? requestedChronicleId,
        CancellationToken cancellationToken
    )
    {
        var chronicleHouseholdId = await ResolveChronicleHouseholdAsync(
            documentChronicleId,
            cancellationToken
        );
        if (documentChronicleId is not null && chronicleHouseholdId is null)
            return (null, false);
        var householdId = !string.IsNullOrWhiteSpace(documentHouseholdId)
            ? documentHouseholdId
            : chronicleHouseholdId;
        if (
            string.IsNullOrWhiteSpace(householdId)
            || HasHouseholdMismatch(documentHouseholdId, chronicleHouseholdId)
        )
            return (null, false);
        if (
            !MatchesRequestedScope(
                householdId,
                documentChronicleId,
                requestedHouseholdId,
                requestedChronicleId
            )
        )
            return (null, false);
        return (new AuthorizedScope(householdId, documentChronicleId), true);
    }

    private static bool HasHouseholdMismatch(
        string? documentHouseholdId,
        string? chronicleHouseholdId
    ) =>
        !string.IsNullOrWhiteSpace(documentHouseholdId)
        && chronicleHouseholdId is not null
        && !string.Equals(documentHouseholdId, chronicleHouseholdId, StringComparison.Ordinal);

    private static bool MatchesRequestedScope(
        string householdId,
        string? documentChronicleId,
        string? requestedHouseholdId,
        string? requestedChronicleId
    ) =>
        ScopeValueMatches(householdId, requestedHouseholdId)
        && ScopeValueMatches(documentChronicleId, requestedChronicleId);

    private async Task<(AuthorizedScope? Scope, bool Valid)> ResolveScopeFromRequestedIdsAsync(
        string entity,
        string? requestedHouseholdId,
        string? requestedChronicleId,
        CancellationToken cancellationToken
    )
    {
        var householdId = ReadNonEmpty(requestedHouseholdId);
        var chronicleId = ReadNonEmpty(requestedChronicleId);
        if (entity == HouseholdsEntity)
        {
            if (householdId is null || chronicleId is not null)
                return (null, false);
            return (new AuthorizedScope(householdId, null), true);
        }

        if (chronicleId is not null)
        {
            var chronicleHouseholdId = await ResolveChronicleHouseholdAsync(
                chronicleId,
                cancellationToken
            );
            if (chronicleHouseholdId is null)
                return (null, false);
            if (
                householdId is not null
                && !string.Equals(householdId, chronicleHouseholdId, StringComparison.Ordinal)
            )
            {
                return (null, false);
            }
            householdId = chronicleHouseholdId;
        }
        if (householdId is null)
            return (null, false);
        return (new AuthorizedScope(householdId, chronicleId), true);
    }

    private async Task<string?> ResolveChronicleHouseholdAsync(
        string? chronicleId,
        CancellationToken cancellationToken
    )
    {
        if (string.IsNullOrWhiteSpace(chronicleId))
            return null;
        var chronicle = await store.FindAsync(
            ChroniclesEntity,
            chronicleId,
            null,
            cancellationToken
        );
        if (chronicle is null || IsDeleted(chronicle))
            return null;
        return ReadNonEmpty(chronicle[HouseholdIdField]?.Value<string>());
    }

    private static bool ScopeValueMatches(string? authoritative, string? requested)
    {
        var normalizedRequested = ReadNonEmpty(requested);
        return normalizedRequested is null
            || (
                authoritative is not null
                && string.Equals(authoritative, normalizedRequested, StringComparison.Ordinal)
            );
    }

    private static bool NonEmptyValueAllowed(string? requested) => ReadNonEmpty(requested) is null;

    private static string? ReadNonEmpty(string? value) =>
        string.IsNullOrWhiteSpace(value) ? null : value;

    private static string? ReadString(JObject document, string property) =>
        document[property]?.Type == JTokenType.String
            ? ReadNonEmpty(document[property]!.Value<string>())
            : null;

    private static bool IsOperationAllowed(string entity, bool read, MemoryWellRole role)
    {
        if (entity == "flags")
            return role == MemoryWellRole.Owner;

        if (read)
            return role
                is MemoryWellRole.Owner
                    or MemoryWellRole.FullContributor
                    or MemoryWellRole.Observer;

        return entity switch
        {
            HouseholdsEntity or ChroniclesEntity or ContributorsEntity or "invites" => role
                == MemoryWellRole.Owner,
            "memories" or "transcripts" or "prompts" or "aliasHistory" or "uploads" => role
                is MemoryWellRole.Owner
                    or MemoryWellRole.FullContributor,
            _ => false,
        };
    }

    private async Task<bool> IsMemoryOperationAllowedAsync(
        MemoryWellRole role,
        bool read,
        string? targetHouseholdId,
        BffMembership membership,
        JObject? document,
        CancellationToken cancellationToken
    )
    {
        if (document is null)
            return true;

        var contributorId = document["contributorId"]?.Value<string>();
        var isAuthor = IsPrincipalContributor(contributorId, membership);
        if (!read)
            return role != MemoryWellRole.FullContributor || isAuthor;

        if (
            role
            is not (
                MemoryWellRole.Owner
                or MemoryWellRole.FullContributor
                or MemoryWellRole.Observer
            )
        )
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
        CancellationToken cancellationToken
    )
    {
        if (
            string.IsNullOrWhiteSpace(contributorId) || string.IsNullOrWhiteSpace(targetHouseholdId)
        )
        {
            return null;
        }
        var author = await FindContributorAsync(
            targetHouseholdId,
            contributorId,
            cancellationToken
        );
        if (author is null)
            return null;
        return MemoryWellRoleExtensions.Parse(author["role"]?.Value<string>())
            == MemoryWellRole.Owner;
    }

    private async Task<JObject?> FindContributorAsync(
        string householdId,
        string contributorId,
        CancellationToken cancellationToken
    )
    {
        var contributors = await store.ListAsync(
            ContributorsEntity,
            new Dictionary<string, string> { [HouseholdIdField] = householdId },
            cancellationToken
        );
        return contributors.FirstOrDefault(candidate =>
            !IsDeleted(candidate)
            && (
                contributorId.Equals(
                    candidate["id"]?.Value<string>(),
                    StringComparison.OrdinalIgnoreCase
                )
                || contributorId.Equals(
                    candidate[UserIdField]?.Value<string>(),
                    StringComparison.OrdinalIgnoreCase
                )
            )
        );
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
        if (
            string.IsNullOrWhiteSpace(userId)
            || !userId.Equals(principal.UserId, StringComparison.Ordinal)
        )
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
        if (
            string.IsNullOrWhiteSpace(householdId)
            || string.IsNullOrWhiteSpace(contributorId)
            || string.IsNullOrWhiteSpace(userId)
            || role is null
        )
        {
            return null;
        }
        return new BffMembership(householdId, contributorId, userId, role.Value);
    }

    private static bool IsDeleted(JObject document) =>
        document["isDeleted"]?.Value<bool>() == true
        || !string.IsNullOrWhiteSpace(document["deletedAt"]?.Value<string>());
}
