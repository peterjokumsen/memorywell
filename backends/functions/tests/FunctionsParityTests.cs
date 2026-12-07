using System.Text.Json;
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

    [Fact]
    public void EventGridValidationHandshakeReturnsTheValidationCode()
    {
        using var eventJson = JsonDocument.Parse(
            """{"eventType":"Microsoft.EventGrid.SubscriptionValidationEvent","data":{"validationCode":"abc123"}}""");
        using var normalEvent = JsonDocument.Parse("""{"eventType":"memory.recorded","data":{}}""");

        Assert.Equal("abc123", FunctionBehavior.EventGridValidationCode(eventJson.RootElement));
        Assert.Null(FunctionBehavior.EventGridValidationCode(normalEvent.RootElement));
    }
}
