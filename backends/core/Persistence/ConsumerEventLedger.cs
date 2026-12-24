using System.Globalization;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public sealed class EventLeaseHeldException(string consumer, string eventId)
    : InvalidOperationException(
        $"Event {eventId} is already being processed by consumer {consumer}."
    )
{
    public string Consumer { get; } = consumer;
    public string EventId { get; } = eventId;
}

public sealed class ConsumerEventPoisonException(string consumer, string eventId, int attempts)
    : InvalidOperationException(
        $"Event {eventId} exceeded {attempts} processing attempts for consumer {consumer}."
    )
{
    public string Consumer { get; } = consumer;
    public string EventId { get; } = eventId;
    public int Attempts { get; } = attempts;
}

/// <summary>
/// Durable at-least-once claim ledger for Storage Queue consumers. Claims use
/// conditional Cosmos writes (atomic create/replace) with a lease and bounded
/// attempts. Duplicate events are skipped after completion; a crash or failed
/// handler leaves a retryable claim; stale leases can be reclaimed.
/// </summary>
public sealed class ConsumerEventLedger(
    IDocumentStore documents,
    TimeProvider? timeProvider = null,
    TimeSpan? leaseDuration = null,
    int maxAttempts = ConsumerEventLedger.DefaultMaxAttempts,
    ILogger<ConsumerEventLedger>? logger = null
)
{
    public const int DefaultMaxAttempts = 5;
    public static readonly TimeSpan DefaultLeaseDuration = TimeSpan.FromMinutes(10);
    private const int RetentionDays = 30;
    private const string IdField = "id";
    private const string ConsumerField = "consumer";
    private const string EventIdField = "eventId";
    private const string BusinessKeyField = "businessKey";
    private const string StatusField = "status";
    private const string ProcessingStatus = "processing";
    private const string PendingStatus = "pending";
    private const string ProcessedStatus = "processed";
    private const string PoisonedStatus = "poisoned";
    private const string AttemptsField = "attempts";
    private const string LeaseUntilField = "leaseUntil";
    private const string CreatedAtField = "createdAt";
    private const string UpdatedAtField = "updatedAt";
    private const string CompletedAtField = "completedAt";
    private const string RetentionUntilField = "retentionUntil";
    private const string LastErrorTypeField = "lastErrorType";
    private const string EtagField = "_etag";

    private readonly TimeProvider _timeProvider = timeProvider ?? TimeProvider.System;
    private readonly TimeSpan _leaseDuration = leaseDuration ?? DefaultLeaseDuration;
    private readonly Lock _fallbackGate = new();

    public static string DocumentId(string consumer, string eventId) =>
        Uuid5.Create($"consumer-event|{consumer}|{eventId}").ToString();

    public async Task<bool> ExecuteOnceAsync(
        string consumer,
        string eventId,
        string? businessKey,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken = default
    )
    {
        ArgumentNullException.ThrowIfNull(handler);
        if (string.IsNullOrWhiteSpace(consumer) || string.IsNullOrWhiteSpace(eventId))
            throw new InvalidOperationException(
                "Consumer and event id are required for durable claims."
            );

        if (documents is IConditionalDocumentStore conditional)
            return await ExecuteConditionalAsync(
                conditional,
                consumer,
                eventId,
                businessKey,
                handler,
                cancellationToken
            );
        lock (_fallbackGate)
        {
            return ExecuteFallbackAsync(consumer, eventId, businessKey, handler, cancellationToken)
                .GetAwaiter()
                .GetResult();
        }
    }

    private async Task<bool> ExecuteConditionalAsync(
        IConditionalDocumentStore store,
        string consumer,
        string eventId,
        string? businessKey,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken
    )
    {
        var id = DocumentId(consumer, eventId);
        var existing = await store.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            id,
            consumer,
            cancellationToken
        );
        if (existing is not null)
            return await ContinueExistingAsync(
                store,
                existing,
                consumer,
                eventId,
                businessKey,
                handler,
                cancellationToken
            );

        var created = NewRecord(id, consumer, eventId, businessKey, _timeProvider.GetUtcNow());
        if (
            await store.TryCreateAsync(
                DocumentContainers.ConsumerEventsContainer,
                created,
                cancellationToken
            )
        )
            return await RunClaimedAsync(store, created, handler, cancellationToken);
        existing = await store.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            id,
            consumer,
            cancellationToken
        );
        if (existing is null)
            throw new EventLeaseHeldException(consumer, eventId);
        return await ContinueExistingAsync(
            store,
            existing,
            consumer,
            eventId,
            businessKey,
            handler,
            cancellationToken
        );
    }

    private async Task<bool> ContinueExistingAsync(
        IConditionalDocumentStore store,
        JObject existing,
        string consumer,
        string eventId,
        string? businessKey,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken
    )
    {
        var observed = existing;
        while (true)
        {
            var status = observed[StatusField]?.Value<string>();
            if (string.Equals(status, ProcessedStatus, StringComparison.Ordinal))
                return false;
            if (string.Equals(status, PoisonedStatus, StringComparison.Ordinal))
                throw new ConsumerEventPoisonException(consumer, eventId, Attempts(observed));

            var now = _timeProvider.GetUtcNow();
            if (ParseTime(observed[LeaseUntilField]?.Value<string>()) > now)
                throw new EventLeaseHeldException(consumer, eventId);

            var attempts = Attempts(observed) + 1;
            if (attempts > maxAttempts)
            {
                await MarkPoisonedAsync(store, observed, attempts, now, cancellationToken);
                throw new ConsumerEventPoisonException(consumer, eventId, attempts);
            }

            var claim = BuildClaim(observed, businessKey, attempts, now, _leaseDuration);
            if (await TryReplaceAsync(store, observed, claim, cancellationToken))
                return await RunClaimedAsync(store, claim, handler, cancellationToken);

            observed = await ReloadAsync(store, observed, consumer, eventId, cancellationToken);
        }
    }

    private static async Task<JObject> ReloadAsync(
        IConditionalDocumentStore store,
        JObject observed,
        string consumer,
        string eventId,
        CancellationToken cancellationToken
    )
    {
        var id = observed[IdField]?.Value<string>() ?? DocumentId(consumer, eventId);
        return await store.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            id,
            consumer,
            cancellationToken
        ) ?? throw new EventLeaseHeldException(consumer, eventId);
    }

    private static JObject BuildClaim(
        JObject observed,
        string? businessKey,
        int attempts,
        DateTimeOffset now,
        TimeSpan leaseDuration
    )
    {
        var claim = (JObject)observed.DeepClone();
        claim[StatusField] = ProcessingStatus;
        claim[AttemptsField] = attempts;
        claim[LeaseUntilField] = Timestamp(now + leaseDuration);
        claim[UpdatedAtField] = Timestamp(now);
        if (!string.IsNullOrWhiteSpace(businessKey))
            claim[BusinessKeyField] = businessKey;
        return claim;
    }

    private static async Task MarkPoisonedAsync(
        IConditionalDocumentStore store,
        JObject observed,
        int attempts,
        DateTimeOffset now,
        CancellationToken cancellationToken
    )
    {
        var poisoned = (JObject)observed.DeepClone();
        poisoned[StatusField] = PoisonedStatus;
        poisoned[AttemptsField] = attempts;
        poisoned[LeaseUntilField] = null;
        poisoned[UpdatedAtField] = Timestamp(now);
        var etag = observed[EtagField]?.Value<string>() ?? "";
        await store.TryReplaceAsync(
            DocumentContainers.ConsumerEventsContainer,
            poisoned,
            etag,
            cancellationToken
        );
    }

    private async Task<bool> RunClaimedAsync(
        IConditionalDocumentStore store,
        JObject record,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken
    )
    {
        try
        {
            await handler(cancellationToken);
        }
        catch (Exception exception)
        {
            await MarkPendingAsync(store, record, exception, cancellationToken);
            throw;
        }

        var now = _timeProvider.GetUtcNow();
        var processed = (JObject)record.DeepClone();
        processed[StatusField] = ProcessedStatus;
        processed[LeaseUntilField] = null;
        processed[CompletedAtField] = Timestamp(now);
        processed[UpdatedAtField] = Timestamp(now);
        if (await TryReplaceAsync(store, record, processed, cancellationToken))
            return true;

        var latest = await store.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            record[IdField]?.Value<string>() ?? "",
            record[ConsumerField]?.Value<string>(),
            cancellationToken
        );
        if (
            latest is not null
            && string.Equals(
                latest[StatusField]?.Value<string>(),
                ProcessedStatus,
                StringComparison.Ordinal
            )
        )
            return false;
        throw new EventLeaseHeldException(
            record[ConsumerField]?.Value<string>() ?? "",
            record[EventIdField]?.Value<string>() ?? ""
        );
    }

    private async Task MarkPendingAsync(
        IConditionalDocumentStore store,
        JObject record,
        Exception exception,
        CancellationToken cancellationToken
    )
    {
        var pending = (JObject)record.DeepClone();
        pending[StatusField] = PendingStatus;
        pending[LeaseUntilField] = null;
        pending[LastErrorTypeField] = exception.GetType().Name;
        pending[UpdatedAtField] = Timestamp(_timeProvider.GetUtcNow());
        try
        {
            await TryReplaceAsync(store, record, pending, cancellationToken);
        }
        catch (Exception updateException)
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(
                    updateException,
                    "Could not release consumer claim for {Consumer} event {EventId}",
                    record[ConsumerField],
                    record[EventIdField]
                );
        }
    }

    private static async Task<bool> TryReplaceAsync(
        IConditionalDocumentStore store,
        JObject observed,
        JObject replacement,
        CancellationToken cancellationToken
    )
    {
        var etag = observed[EtagField]?.Value<string>() ?? "";
        return etag.Length > 0
            && await store.TryReplaceAsync(
                DocumentContainers.ConsumerEventsContainer,
                replacement,
                etag,
                cancellationToken
            );
    }

    private JObject NewRecord(
        string id,
        string consumer,
        string eventId,
        string? businessKey,
        DateTimeOffset now
    ) =>
        new()
        {
            [IdField] = id,
            [ConsumerField] = consumer,
            [EventIdField] = eventId,
            [BusinessKeyField] = businessKey,
            [StatusField] = ProcessingStatus,
            [AttemptsField] = 1,
            [LeaseUntilField] = Timestamp(now + _leaseDuration),
            [CreatedAtField] = Timestamp(now),
            [UpdatedAtField] = Timestamp(now),
            [RetentionUntilField] = Timestamp(now.AddDays(RetentionDays)),
        };

    private async Task<bool> ExecuteFallbackAsync(
        string consumer,
        string eventId,
        string? businessKey,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken
    )
    {
        var id = DocumentId(consumer, eventId);
        var now = _timeProvider.GetUtcNow();
        var existing = await documents.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            id,
            consumer,
            cancellationToken
        );
        if (
            existing is not null
            && string.Equals(
                existing[StatusField]?.Value<string>(),
                ProcessedStatus,
                StringComparison.Ordinal
            )
        )
            return false;
        if (existing is not null && ParseTime(existing[LeaseUntilField]?.Value<string>()) > now)
            throw new EventLeaseHeldException(consumer, eventId);
        var attempts = (existing is null ? 0 : Attempts(existing)) + 1;
        if (attempts > maxAttempts)
            throw new ConsumerEventPoisonException(consumer, eventId, attempts);
        var record = NewRecord(id, consumer, eventId, businessKey, now);
        record[AttemptsField] = attempts;
        await documents.UpsertAsync(
            DocumentContainers.ConsumerEventsContainer,
            record,
            cancellationToken
        );
        try
        {
            await handler(cancellationToken);
        }
        catch (Exception exception)
        {
            await ReleaseFallbackAsync(record, exception, cancellationToken);
            throw;
        }
        record[StatusField] = ProcessedStatus;
        record[LeaseUntilField] = null;
        record[CompletedAtField] = Timestamp(_timeProvider.GetUtcNow());
        record[UpdatedAtField] = record[CompletedAtField];
        await documents.UpsertAsync(
            DocumentContainers.ConsumerEventsContainer,
            record,
            cancellationToken
        );
        return true;
    }

    private async Task ReleaseFallbackAsync(
        JObject record,
        Exception exception,
        CancellationToken cancellationToken
    )
    {
        record[StatusField] = PendingStatus;
        record[LeaseUntilField] = null;
        record[LastErrorTypeField] = exception.GetType().Name;
        record[UpdatedAtField] = Timestamp(_timeProvider.GetUtcNow());
        await documents.UpsertAsync(
            DocumentContainers.ConsumerEventsContainer,
            record,
            cancellationToken
        );
    }

    private static int Attempts(JObject record) => record[AttemptsField]?.Value<int>() ?? 0;

    private static DateTimeOffset? ParseTime(string? value) =>
        DateTimeOffset.TryParse(
            value,
            CultureInfo.InvariantCulture,
            DateTimeStyles.RoundtripKind,
            out var parsed
        )
            ? parsed
            : null;

    private static string Timestamp(DateTimeOffset value) =>
        value.ToString("O", CultureInfo.InvariantCulture);
}
