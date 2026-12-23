namespace MemoryWell.Core.Security;

/// <summary>
/// Domain roles used by MemoryWell. The string values match the web/domain
/// model in <c>libs/ts-lib-domain</c>.
/// </summary>
public enum MemoryWellRole
{
    Owner,
    FullContributor,
    Observer,
    Recipient,
}

public static class MemoryWellRoleExtensions
{
    public const string OwnerName = "Owner";
    public const string FullContributorName = "Full Contributor";
    public const string ObserverName = "Observer";
    public const string RecipientName = "Recipient";

    public static string ToDisplayName(this MemoryWellRole role) =>
        role switch
        {
            MemoryWellRole.Owner => OwnerName,
            MemoryWellRole.FullContributor => FullContributorName,
            MemoryWellRole.Observer => ObserverName,
            MemoryWellRole.Recipient => RecipientName,
            _ => ObserverName,
        };

    public static MemoryWellRole? Parse(string? value)
    {
        if (string.IsNullOrWhiteSpace(value))
            return null;

        var normalized = value.Trim().ToLowerInvariant();
        return normalized switch
        {
            "owner" or "admin" or "administrator" => MemoryWellRole.Owner,
            "full contributor" or "full-contributor" or "full_contributor" or "contributor" =>
                MemoryWellRole.FullContributor,
            "observer" or "guest" or "viewer" => MemoryWellRole.Observer,
            "recipient" => MemoryWellRole.Recipient,
            _ => null,
        };
    }

    public static bool CanContribute(this MemoryWellRole? role) =>
        role is MemoryWellRole.Owner or MemoryWellRole.FullContributor;

    public static bool IsOwner(this MemoryWellRole? role) => role == MemoryWellRole.Owner;

    public static bool CanManageCircle(this MemoryWellRole? role) => role.IsOwner();

    public static bool CanReviewFlags(this MemoryWellRole? role) => role.IsOwner();

    public static int Privilege(this MemoryWellRole? role) =>
        role switch
        {
            MemoryWellRole.Owner => 4,
            MemoryWellRole.FullContributor => 3,
            MemoryWellRole.Recipient => 2,
            MemoryWellRole.Observer => 1,
            _ => 0,
        };
}

/// <summary>
/// Verified principal identity extracted from an Easy Auth / Static Web Apps
/// principal envelope. Claims are intentionally immutable once parsed so the
/// downstream authorization checks cannot be mutated by request handlers.
/// </summary>
public sealed record AuthenticatedPrincipal(
    string UserId,
    string UserDetails,
    IReadOnlySet<MemoryWellRole> Roles,
    IReadOnlySet<string> HouseholdIds,
    IReadOnlySet<string> ChronicleIds,
    string IdentityProvider = "aad",
    string? RawPrincipalHeader = null)
{
    public MemoryWellRole? PrimaryRole =>
        Roles.Count == 0 ? null : Roles.OrderByDescending(role => ((MemoryWellRole?)role).Privilege()).First();

    public bool HasRole(MemoryWellRole role) => Roles.Contains(role);

    public bool IsOwner => HasRole(MemoryWellRole.Owner);

    public bool CanContribute =>
        HasRole(MemoryWellRole.Owner) || HasRole(MemoryWellRole.FullContributor);
}

public static class PrincipalScope
{
    public static bool CanAccessChronicle(
        this AuthenticatedPrincipal? principal,
        string? chronicleId) =>
        principal is not null
        && (principal.ChronicleIds.Count == 0
            || (chronicleId is not null && principal.ChronicleIds.Contains(chronicleId)));

    public static bool CanAccessHousehold(
        this AuthenticatedPrincipal? principal,
        string? householdId) =>
        principal is not null
        && (principal.HouseholdIds.Count == 0
            || (householdId is not null && principal.HouseholdIds.Contains(householdId)));
}
