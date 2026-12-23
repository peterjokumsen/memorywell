using MemoryWell.Functions;

namespace MemoryWell.Functions.Tests;

public sealed class FunctionsParityTests
{
    [Fact]
    public void InviteClaimOnlyRequiresAndTrimsTheQueryToken()
    {
        Assert.Null(FunctionBehavior.InviteToken(null));
        Assert.Null(FunctionBehavior.InviteToken("  "));
        Assert.Equal("secret", FunctionBehavior.InviteToken(" secret "));
    }
}
