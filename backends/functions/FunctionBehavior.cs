using MemoryWell.Core.Invites;

namespace MemoryWell.Functions;

public static class FunctionBehavior
{
    public static string? InviteToken(string? queryToken) =>
        MemoryWell.Core.Invites.InviteToken.Normalize(queryToken);

}
