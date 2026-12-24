using MemoryWell.Core.Security;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed record BffMembership(
    string HouseholdId,
    string ContributorId,
    string UserId,
    MemoryWellRole Role
);

/// <summary>
/// Server-authoritative authenticated session contract. Membership roles are
/// resolved exclusively from Cosmos contributor documents matching the
/// verified principal userId, with the bootstrap state exposing only the
/// one-time first-household setup capability.
/// </summary>
public sealed class BffSessionService(
    BffAuthorizationService authorization,
    BffInstanceOwnerService owners,
    IBffCosmosStore store
)
{
    public async Task<BffResult> GetAsync(
        AuthenticatedPrincipal? principal,
        CancellationToken cancellationToken
    )
    {
        if (principal is null)
            return Error(401, "Unauthorized");
        if (!store.IsConfigured)
            return Error(503, "Cosmos not configured");

        var memberships = await authorization.ResolveMembershipsAsync(principal, cancellationToken);
        var canInitialize =
            memberships.Count == 0
            && await owners.CanInitializeHouseholdAsync(principal, cancellationToken);
        var status = ResolveStatus(memberships.Count > 0, canInitialize);
        var membershipArray = new JArray(
            memberships.Select(membership => new JObject
            {
                ["householdId"] = membership.HouseholdId,
                ["contributorId"] = membership.ContributorId,
                ["role"] = membership.Role.ToDisplayName(),
            })
        );
        var response = new JObject
        {
            ["status"] = status,
            ["user"] = new JObject
            {
                ["userId"] = principal.UserId,
                ["displayName"] = principal.UserDetails,
                ["identityProvider"] = principal.IdentityProvider,
            },
            ["memberships"] = membershipArray,
            ["canInitializeHousehold"] = canInitialize,
        };
        return BffResult.Json(200, response.ToString());
    }

    private static string ResolveStatus(bool hasMemberships, bool canInitialize)
    {
        if (hasMemberships)
            return "ready";
        return canInitialize ? "setup_required" : "unassigned";
    }

    private static BffResult Error(int status, string detail) =>
        BffResult.Json(status, new JObject { ["detail"] = detail }.ToString());
}
