using System.Text;
using Azure.Messaging.ServiceBus;
using MemoryWell.Core.Persistence;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class ServiceBusGuardianFunction(
    GuardianMessageHandler handler,
    ILogger<ServiceBusGuardianFunction> logger)
{
    [Function("sb_guardian")]
    public async Task Run(
        [ServiceBusTrigger(
            "memory.recorded",
            "guardian-review",
            Connection = "ServiceBusConnection")]
        ServiceBusReceivedMessage message,
        CancellationToken cancellationToken)
    {
        var body = Encoding.UTF8.GetString(message.Body);
        if (logger.IsEnabled(LogLevel.Information))
            logger.LogInformation("guardian review processing message {MessageId}", message.MessageId);
        await handler.HandleAsync(body, cancellationToken);
    }
}
