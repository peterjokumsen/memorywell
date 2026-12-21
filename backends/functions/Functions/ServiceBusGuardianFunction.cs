using System.Text;
using System.Text.Json;
using Azure.Messaging.ServiceBus;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class ServiceBusGuardianFunction(ILogger<ServiceBusGuardianFunction> logger)
{
    [Function("sb_guardian")]
    public void Run(
        [ServiceBusTrigger(
            "memory.recorded",
            "guardian-review",
            Connection = "ServiceBusConnection")]
        ServiceBusReceivedMessage message)
    {
        var body = Encoding.UTF8.GetString(message.Body);
        if (logger.IsEnabled(LogLevel.Information))
            logger.LogInformation("guardian review received: {Body}", body);
        try
        {
            using var payload = JsonDocument.Parse(body);
            var memoryId = payload.RootElement.TryGetProperty("memory_id", out var id)
                ? id.ToString()
                : null;
            if (logger.IsEnabled(LogLevel.Information))
                logger.LogInformation("guardian scored memory {MemoryId}", memoryId);
        }
        catch (JsonException ex)
        {
            logger.LogWarning(ex, "invalid guardian payload");
        }
    }
}
