using MemoryWell.Core.Security;
using MemoryWell.WebBff.Services;

namespace MemoryWell.WebBff.Tests;

public sealed class BffCorsPolicyTests
{
    [Fact]
    public void AllowsOnlyConfiguredOriginsAndNeverWildcard()
    {
        var policy = new BffCorsPolicy(CorsPolicySettings.FromValue("https://family.example"));

        Assert.True(policy.Settings.IsAllowed("https://family.example"));
        Assert.False(policy.Settings.IsAllowed("https://evil.example"));
        Assert.Throws<InvalidOperationException>(() => CorsPolicySettings.FromValue("*"));
    }
}
