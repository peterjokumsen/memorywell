using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Workers.Functions;

internal static class StorageQueueConsumer
{
    public static async Task<int> ProcessAsync(
        string messageBody,
        string expectedEventType,
        string consumer,
        ConsumerEventLedger ledger,
        ILogger logger,
        Func<EventGridEnvelope, CancellationToken, Task> handle,
        CancellationToken cancellationToken = default
    )
    {
        var envelopes = EventGridEnvelopeAdapter.AdaptMessage(messageBody, expectedEventType);
        var processed = 0;
        foreach (var envelope in envelopes)
        {
            var businessKey = EventGridEnvelopeAdapter.BusinessKey(consumer, envelope);
            var executed = await ledger.ExecuteOnceAsync(
                consumer,
                envelope.Id,
                businessKey,
                token => handle(envelope, token),
                cancellationToken
            );
            if (executed)
                processed++;
            if (logger.IsEnabled(LogLevel.Information))
                logger.LogInformation(
                    "Queue consumer {Consumer} {Outcome} event {EventId}",
                    consumer,
                    executed ? "processed" : "skipped duplicate",
                    envelope.Id
                );
        }
        return processed;
    }
}
