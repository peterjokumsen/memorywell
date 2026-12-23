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
/// Server-side authorization for BFF CRUD. Roles come from the verified
/// principal claims and, when present, the household contributor membership
/// document, so a client cannot grant itself owner access by changing a query
/// parameter or payload field.
/// </summary>
public sealed class BffAuthorizationService(IBffCosmosStore store)
{
    private const string ChroniclesEntity = "chronicles";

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

        var read = method == "GET";
        var targetHouseholdId = await ResolveHouseholdIdAsync(entity, householdId, document, cancellationToken);
        if (principal.HouseholdIds.Count > 0
            && (targetHouseholdId is null || !principal.HouseholdIds.Contains(targetHouseholdId)))
        {
            return BffAccessDecision.Forbidden();
        }
        if (!IsChronicleScopeAllowed(principal, entity, document, chronicleId))
            return BffAccessDecision.Forbidden();
        var membership = await FindMembershipAsync(principal, targetHouseholdId, cancellationToken);

        MemoryWellRole? role;
        if (membership is not null)
        {
            role = MemoryWellRoleExtensions.Parse(membership["role"]?.Value<string>());
        }
        else
        {
            role = principal.PrimaryRole;
        }

        if (role is null)
            return BffAccessDecision.Forbidden();

        if (!IsOperationAllowed(entity, read, role.Value))
            return BffAccessDecision.Forbidden();

        if (entity == "memories"
            && !await IsMemoryOperationAllowedAsync(
                principal,
                role.Value,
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

    private static readonly HashSet<string> ChronicleScopedEntities = new(StringComparer.Ordinal)
    {
        ChroniclesEntity,
        "prompts",
        "memories",
        "transcripts",
        "flags",
        "aliasHistory",
    };

    private static bool IsChronicleScopeAllowed(
        AuthenticatedPrincipal principal,
        string entity,
        JObject? document,
        string? scopedChronicleId)
    {
        if (principal.ChronicleIds.Count == 0)
            return true;
        var chronicleId = scopedChronicleId;
        if (string.IsNullOrWhiteSpace(chronicleId))
            chronicleId = document?["chronicleId"]?.Value<string>();
        if (entity == ChroniclesEntity && string.IsNullOrWhiteSpace(chronicleId))
            chronicleId = document?["id"]?.Value<string>();
        if (string.IsNullOrWhiteSpace(chronicleId))
            return !ChronicleScopedEntities.Contains(entity);
        return principal.ChronicleIds.Contains(chronicleId);
    }

    private async Task<bool> IsMemoryOperationAllowedAsync(
        AuthenticatedPrincipal principal,
        MemoryWellRole role,
        bool read,
        string? targetHouseholdId,
        JObject? membership,
        JObject? document,
        CancellationToken cancellationToken)
    {
        if (document is null)
            return true;

        var contributorId = document["contributorId"]?.Value<string>();
        var isAuthor = IsPrincipalContributor(principal, contributorId, membership);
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

    public async Task<bool> CanReadDocumentAsync(
        AuthenticatedPrincipal? principal,
        string entity,
        JObject document,
        CancellationToken cancellationToken)
    {
        var decision = await AuthorizeAsync(principal, entity, "GET", null, document, cancellationToken);
        return decision.Allowed;
    }

    public async Task<JObject?> FindMembershipAsync(
        AuthenticatedPrincipal principal,
        string? householdId,
        CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(householdId))
            return null;

        var contributors = await store.ListAsync(
            "contributors",
            new Dictionary<string, string> { ["householdId"] = householdId },
            cancellationToken);
        return contributors.FirstOrDefault(contributor => MatchesPrincipal(principal, contributor));
    }

    private async Task<string?> ResolveHouseholdIdAsync(
        string entity,
        string? householdId,
        JObject? document,
        CancellationToken cancellationToken)
    {
        if (!string.IsNullOrWhiteSpace(householdId))
            return householdId;
        if (document is null)
            return null;

        if (entity == "households")
            return document["id"]?.Value<string>() ?? document["householdId"]?.Value<string>();

        var docHousehold = document["householdId"]?.Value<string>();
        if (!string.IsNullOrWhiteSpace(docHousehold))
            return docHousehold;

        var chronicleId = document["chronicleId"]?.Value<string>();
        if (string.IsNullOrWhiteSpace(chronicleId))
            return null;

        var chronicle = await store.FindAsync(ChroniclesEntity, chronicleId, null, cancellationToken);
        return chronicle?["householdId"]?.Value<string>();
    }

    private static bool IsOperationAllowed(string entity, bool read, MemoryWellRole role)
    {
        if (entity == "flags")
            return role == MemoryWellRole.Owner;

        if (read)
            return role is MemoryWellRole.Owner or MemoryWellRole.FullContributor or MemoryWellRole.Observer;

        return entity switch
        {
            "households" or ChroniclesEntity or "contributors" or "invites" => role == MemoryWellRole.Owner,
            "memories" or "transcripts" or "prompts" or "aliasHistory" =>
                role is MemoryWellRole.Owner or MemoryWellRole.FullContributor,
            _ => false,
        };
    }

    private async Task<JObject?> FindContributorAsync(
        string householdId,
        string contributorId,
        CancellationToken cancellationToken)
    {
        var contributors = await store.ListAsync(
            "contributors",
            new Dictionary<string, string> { ["householdId"] = householdId },
            cancellationToken);
        return contributors.FirstOrDefault(candidate =>
            contributorId.Equals(candidate["id"]?.Value<string>(), StringComparison.OrdinalIgnoreCase)
            || contributorId.Equals(candidate["userId"]?.Value<string>(), StringComparison.OrdinalIgnoreCase)
            || contributorId.Equals(candidate["contact"]?.Value<string>(), StringComparison.OrdinalIgnoreCase)
            || contributorId.Equals(candidate["email"]?.Value<string>(), StringComparison.OrdinalIgnoreCase));
    }

    private static bool MatchesPrincipal(AuthenticatedPrincipal principal, JObject contributor)
    {
        var values = new[]
        {
            contributor["userId"]?.Value<string>(),
            contributor["contact"]?.Value<string>(),
            contributor["email"]?.Value<string>(),
            contributor["id"]?.Value<string>(),
        };
        return values.Any(value =>
            !string.IsNullOrWhiteSpace(value)
            && (value.Equals(principal.UserId, StringComparison.OrdinalIgnoreCase)
                || value.Equals(principal.UserDetails, StringComparison.OrdinalIgnoreCase)));
    }

    private static bool IsPrincipalContributor(
        AuthenticatedPrincipal principal,
        string? contributorId,
        JObject? membership)
    {
        if (string.IsNullOrWhiteSpace(contributorId))
            return false;
        return contributorId.Equals(principal.UserId, StringComparison.OrdinalIgnoreCase)
            || contributorId.Equals(principal.UserDetails, StringComparison.OrdinalIgnoreCase)
            || (membership?["id"]?.Value<string>()?.Equals(contributorId, StringComparison.OrdinalIgnoreCase) ?? false)
            || (membership?["userId"]?.Value<string>()?.Equals(contributorId, StringComparison.OrdinalIgnoreCase) ?? false);
    }
}
