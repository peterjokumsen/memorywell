namespace MemoryWell.Core.Security;

/// <summary>
/// Role and privacy rules shared by the API and BFF when reading memories.
/// Full Contributors only see their own contributions, Observers see
/// non-private memories, and Owners see everything except memories marked
/// private by another Owner/Admin.
/// </summary>
public static class MemoryVisibility
{
    public static bool CanView(
        bool isPrivate,
        MemoryWellRole? role,
        bool isAuthor,
        bool? authorIsOwner = null)
    {
        return role switch
        {
            MemoryWellRole.FullContributor => isAuthor,
            MemoryWellRole.Observer => !isPrivate,
            MemoryWellRole.Owner => !isPrivate || isAuthor || authorIsOwner == false,
            _ => false,
        };
    }

    public static bool IsAuthor(AuthenticatedPrincipal principal, string? contributorId)
    {
        if (string.IsNullOrWhiteSpace(contributorId))
            return false;
        return contributorId.Equals(principal.UserId, StringComparison.OrdinalIgnoreCase)
            || contributorId.Equals(principal.UserDetails, StringComparison.OrdinalIgnoreCase);
    }
}
