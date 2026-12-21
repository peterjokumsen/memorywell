using System.Text;
using Azure.Messaging.ServiceBus;
using MemoryWell.Core.Persistence;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class ServiceBusProcessingFunctions(
    MemoryWriterHandler memoryWriter,
    MemoryDigestHandler memoryDigest,
    OwnerReviewMessageHandler ownerReview,
    AliasRequestedMessageHandler aliasRequested,
    AliasUpdatedMessageHandler aliasUpdated,
    ILogger<ServiceBusProcessingFunctions> logger)
{
    [Function("sb_memory_writer")]
    public Task MemoryWriter(
        [ServiceBusTrigger("memory.recorded", "memory-writer", Connection = "ServiceBusConnection")]
        ServiceBusReceivedMessage message,
        CancellationToken cancellationToken) =>
        ProcessAsync("memory writer", memoryWriter.HandleAsync, message, cancellationToken);

    [Function("sb_memory_digest")]
    public Task MemoryDigest(
        [ServiceBusTrigger("memory.recorded", "memory-digest", Connection = "ServiceBusConnection")]
        ServiceBusReceivedMessage message,
        CancellationToken cancellationToken) =>
        ProcessAsync("memory digest", memoryDigest.HandleAsync, message, cancellationToken);

    [Function("sb_owner_review")]
    public Task OwnerReview(
        [ServiceBusTrigger("memory.flagged", "owner-review", Connection = "ServiceBusConnection")]
        ServiceBusReceivedMessage message,
        CancellationToken cancellationToken) =>
        ProcessAsync("owner review", ownerReview.HandleAsync, message, cancellationToken);

    [Function("sb_alias_requested")]
    public Task AliasRequested(
        [ServiceBusTrigger("alias.requested", "guardian-review", Connection = "ServiceBusConnection")]
        ServiceBusReceivedMessage message,
        CancellationToken cancellationToken) =>
        ProcessAsync("alias requested", aliasRequested.HandleAsync, message, cancellationToken);

    [Function("sb_alias_updated")]
    public Task AliasUpdated(
        [ServiceBusTrigger("alias.updated", "guardian-review", Connection = "ServiceBusConnection")]
        ServiceBusReceivedMessage message,
        CancellationToken cancellationToken) =>
        ProcessAsync("alias updated", aliasUpdated.HandleAsync, message, cancellationToken);

    private async Task ProcessAsync(
        string label,
        Func<string, CancellationToken, Task> handler,
        ServiceBusReceivedMessage message,
        CancellationToken cancellationToken)
    {
        if (logger.IsEnabled(LogLevel.Information))
            logger.LogInformation("{Label} processing message {MessageId}", label, message.MessageId);
        await handler(Encoding.UTF8.GetString(message.Body), cancellationToken);
    }
}
