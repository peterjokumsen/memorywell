using System.Text;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Workers.Functions;

public sealed class QueueCadenceFunction(
    CadencePromptService cadence,
    ConsumerEventLedger ledger,
    ILogger<QueueCadenceFunction> logger
)
{
    public const string QueueName = "cadence";
    public const string ExpectedEventType = "checkin.due";
    public const string ConsumerName = "cadence";

    [Function("queue_cadence")]
    public Task Run(
        [QueueTrigger(QueueName, Connection = "AzureWebJobsStorage")] string message,
        CancellationToken cancellationToken
    ) =>
        StorageQueueConsumer.ProcessAsync(
            message,
            ExpectedEventType,
            ConsumerName,
            ledger,
            logger,
            async (envelope, token) => await cadence.HandleAsync(envelope.Data, null, token),
            cancellationToken
        );
}

public sealed class QueueTranscriptionFunction(
    ConsumerEventLedger ledger,
    ILogger<QueueTranscriptionFunction> logger
)
{
    public const string QueueName = "transcription";
    public const string ExpectedEventType = "voice.received";
    public const string ConsumerName = "transcription";

    [Function("queue_transcription")]
    public Task Run(
        [QueueTrigger(QueueName, Connection = "AzureWebJobsStorage")] string message,
        CancellationToken cancellationToken
    ) =>
        StorageQueueConsumer.ProcessAsync(
            message,
            ExpectedEventType,
            ConsumerName,
            ledger,
            logger,
            (envelope, _) =>
            {
                var memoryId = MessagePayload.ReadString(envelope.Data, "memory_id")
                    ?? MessagePayload.ReadString(envelope.Data, "memoryId");
                if (logger.IsEnabled(LogLevel.Information))
                    logger.LogInformation(
                        "transcription job received: event_id={EventId} memory_id={MemoryId} bytes={BodyLength}",
                        envelope.Id,
                        memoryId,
                        Encoding.UTF8.GetByteCount(envelope.FlattenedPayloadJson)
                    );
                return Task.CompletedTask;
            },
            cancellationToken
        );
}

public sealed class QueueMemoryWriterFunction(
    MemoryWriterHandler handler,
    ConsumerEventLedger ledger,
    ILogger<QueueMemoryWriterFunction> logger
)
{
    public const string QueueName = "memory-writer";
    public const string ExpectedEventType = "memory.recorded";
    public const string ConsumerName = "memory-writer";

    [Function("queue_memory_writer")]
    public Task Run(
        [QueueTrigger(QueueName, Connection = "AzureWebJobsStorage")] string message,
        CancellationToken cancellationToken
    ) =>
        StorageQueueConsumer.ProcessAsync(
            message,
            ExpectedEventType,
            ConsumerName,
            ledger,
            logger,
            (envelope, token) => handler.HandleAsync(envelope.FlattenedPayloadJson, token),
            cancellationToken
        );
}

public sealed class QueueMemoryDigestFunction(
    MemoryDigestHandler handler,
    ConsumerEventLedger ledger,
    ILogger<QueueMemoryDigestFunction> logger
)
{
    public const string QueueName = "memory-digest";
    public const string ExpectedEventType = "memory.recorded";
    public const string ConsumerName = "memory-digest";

    [Function("queue_memory_digest")]
    public Task Run(
        [QueueTrigger(QueueName, Connection = "AzureWebJobsStorage")] string message,
        CancellationToken cancellationToken
    ) =>
        StorageQueueConsumer.ProcessAsync(
            message,
            ExpectedEventType,
            ConsumerName,
            ledger,
            logger,
            (envelope, token) => handler.HandleAsync(envelope.FlattenedPayloadJson, token),
            cancellationToken
        );
}

public sealed class QueueGuardianReviewFunction(
    GuardianMessageHandler handler,
    ConsumerEventLedger ledger,
    ILogger<QueueGuardianReviewFunction> logger
)
{
    public const string QueueName = "guardian-review";
    public const string ExpectedEventType = "memory.recorded";
    public const string ConsumerName = "guardian-review";

    [Function("queue_guardian_review")]
    public Task Run(
        [QueueTrigger(QueueName, Connection = "AzureWebJobsStorage")] string message,
        CancellationToken cancellationToken
    ) =>
        StorageQueueConsumer.ProcessAsync(
            message,
            ExpectedEventType,
            ConsumerName,
            ledger,
            logger,
            (envelope, token) => handler.HandleAsync(envelope.FlattenedPayloadJson, token),
            cancellationToken
        );
}

public sealed class QueueOwnerReviewFunction(
    OwnerReviewMessageHandler handler,
    ConsumerEventLedger ledger,
    ILogger<QueueOwnerReviewFunction> logger
)
{
    public const string QueueName = "owner-review";
    public const string ExpectedEventType = "memory.flagged";
    public const string ConsumerName = "owner-review";

    [Function("queue_owner_review")]
    public Task Run(
        [QueueTrigger(QueueName, Connection = "AzureWebJobsStorage")] string message,
        CancellationToken cancellationToken
    ) =>
        StorageQueueConsumer.ProcessAsync(
            message,
            ExpectedEventType,
            ConsumerName,
            ledger,
            logger,
            (envelope, token) => handler.HandleAsync(envelope.FlattenedPayloadJson, token),
            cancellationToken
        );
}

public sealed class QueueAliasRequestedFunction(
    AliasRequestedMessageHandler handler,
    ConsumerEventLedger ledger,
    ILogger<QueueAliasRequestedFunction> logger
)
{
    public const string QueueName = "alias-requested";
    public const string ExpectedEventType = "alias.requested";
    public const string ConsumerName = "alias-requested";

    [Function("queue_alias_requested")]
    public Task Run(
        [QueueTrigger(QueueName, Connection = "AzureWebJobsStorage")] string message,
        CancellationToken cancellationToken
    ) =>
        StorageQueueConsumer.ProcessAsync(
            message,
            ExpectedEventType,
            ConsumerName,
            ledger,
            logger,
            (envelope, token) => handler.HandleAsync(envelope.FlattenedPayloadJson, token),
            cancellationToken
        );
}

public sealed class QueueAliasUpdatedFunction(
    AliasUpdatedMessageHandler handler,
    ConsumerEventLedger ledger,
    ILogger<QueueAliasUpdatedFunction> logger
)
{
    public const string QueueName = "alias-updated";
    public const string ExpectedEventType = "alias.updated";
    public const string ConsumerName = "alias-updated";

    [Function("queue_alias_updated")]
    public Task Run(
        [QueueTrigger(QueueName, Connection = "AzureWebJobsStorage")] string message,
        CancellationToken cancellationToken
    ) =>
        StorageQueueConsumer.ProcessAsync(
            message,
            ExpectedEventType,
            ConsumerName,
            ledger,
            logger,
            (envelope, token) => handler.HandleAsync(envelope.FlattenedPayloadJson, token),
            cancellationToken
        );
}
