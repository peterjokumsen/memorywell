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
/// principal envelope. Only identity fields are carried here; domain roles and
/// household/chronicle scopes are resolved server-side from Cosmos membership
/// documents so client or claim modifications cannot grant access.
/// </summary>
public sealed record AuthenticatedPrincipal(
    string UserId,
    string UserDetails,
    string IdentityProvider = "aad",
    string? RawPrincipalHeader = null
);
