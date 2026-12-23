using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public sealed class EventLeaseHeldException(string consumer, string eventId)
    : InvalidOperationException($"Event {eventId} is already being processed by consumer {consumer}.")
{
    public string Consumer { get; } = consumer;
    public string EventId { get; } = eventId;
}

public sealed class ConsumerEventPoisonException(string consumer, string eventId, int attempts)
    : InvalidOperationException($"Event {eventId} exceeded {attempts} processing attempts for consumer {consumer}.")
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
    ILogger<ConsumerEventLedger>? logger = null)
{
    public const int DefaultMaxAttempts = 5;
    public static readonly TimeSpan DefaultLeaseDuration = TimeSpan.FromMinutes(10);
    private const int RetentionDays = 30;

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
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(handler);
        if (string.IsNullOrWhiteSpace(consumer) || string.IsNullOrWhiteSpace(eventId))
            throw new InvalidOperationException("Consumer and event id are required for durable claims.");

        var conditional = documents as IConditionalDocumentStore;
        if (conditional is not null)
            return await ExecuteConditionalAsync(conditional, consumer, eventId, businessKey, handler, cancellationToken);
        lock (_fallbackGate)
        {
            return ExecuteFallbackAsync(consumer, eventId, businessKey, handler, cancellationToken)
                .GetAwaiter().GetResult();
        }
    }

    private async Task<bool> ExecuteConditionalAsync(
        IConditionalDocumentStore store,
        string consumer,
        string eventId,
        string? businessKey,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken)
    {
        var id = DocumentId(consumer, eventId);
        var now = _timeProvider.GetUtcNow();
        var existing = await store.GetAsync(DocumentContainers.ConsumerEventsContainer, id, consumer, cancellationToken);
        if (existing is null)
        {
            var created = NewRecord(id, consumer, eventId, businessKey, now);
            if (await store.TryCreateAsync(DocumentContainers.ConsumerEventsContainer, created, cancellationToken))
                return await RunClaimedAsync(store, created, handler, cancellationToken);
            existing = await store.GetAsync(DocumentContainers.ConsumerEventsContainer, id, consumer, cancellationToken);
            if (existing is null)
                throw new EventLeaseHeldException(consumer, eventId);
        }
        return await ContinueExistingAsync(store, existing, consumer, eventId, businessKey, handler, cancellationToken);
    }

    private async Task<bool> ContinueExistingAsync(
        IConditionalDocumentStore store,
        JObject existing,
        string consumer,
        string eventId,
        string? businessKey,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken)
    {
        var observed = existing;
        while (true)
        {
            var status = observed["status"]?.Value<string>();
            if (string.Equals(status, "processed", StringComparison.Ordinal))
                return false;
            if (string.Equals(status, "poisoned", StringComparison.Ordinal))
                throw new ConsumerEventPoisonException(consumer, eventId, observed["attempts"]?.Value<int>() ?? maxAttempts);

            var now = _timeProvider.GetUtcNow();
            var leaseUntil = ParseTime(observed["leaseUntil"]?.Value<string>());
            if (leaseUntil > now)
                throw new EventLeaseHeldException(consumer, eventId);

            var attempts = (observed["attempts"]?.Value<int>() ?? 0) + 1;
            if (attempts > maxAttempts)
            {
                observed["status"] = "poisoned";
                observed["attempts"] = attempts;
                observed["leaseUntil"] = null;
                observed["updatedAt"] = now.ToString("O");
                await TryReplace(store, observed, cancellationToken);
                throw new ConsumerEventPoisonException(consumer, eventId, attempts);
            }

            var previousEtag = observed["_etag"]?.Value<string>() ?? "";
            var claim = (JObject)observed.DeepClone();
            claim["status"] = "processing";
            claim["attempts"] = attempts;
            claim["leaseUntil"] = (now + _leaseDuration).ToString("O");
            claim["updatedAt"] = now.ToString("O");
            if (!string.IsNullOrWhiteSpace(businessKey))
                claim["businessKey"] = businessKey;
            if (!await store.TryReplaceAsync(DocumentContainers.ConsumerEventsContainer, claim, previousEtag, cancellationToken))
            {
                var latest = await store.GetAsync(DocumentContainers.ConsumerEventsContainer, observed["id"]?.Value<string>() ?? "", consumer, cancellationToken);
                if (latest is null)
                    throw new EventLeaseHeldException(consumer, eventId);
                observed = latest;
                continue;
            }
            return await RunClaimedAsync(store, claim, handler, cancellationToken);
        }
    }

    private async Task<bool> RunClaimedAsync(
        IConditionalDocumentStore store,
        JObject record,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken)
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
        processed["status"] = "processed";
        processed["leaseUntil"] = null;
        processed["completedAt"] = now.ToString("O");
        processed["updatedAt"] = now.ToString("O");
        var etag = record["_etag"]?.Value<string>() ?? "";
        if (await store.TryReplaceAsync(DocumentContainers.ConsumerEventsContainer, processed, etag, cancellationToken))
            return true;
        var latest = await store.GetAsync(DocumentContainers.ConsumerEventsContainer, record["id"]?.Value<string>() ?? "", record["consumer"]?.Value<string>(), cancellationToken);
        return !string.Equals(latest?["status"]?.Value<string>(), "processing", StringComparison.Ordinal)
            && string.Equals(latest?["status"]?.Value<string>(), "processed", StringComparison.Ordinal)
            ? false
            : throw new EventLeaseHeldException(record["consumer"]?.Value<string>() ?? "", record["eventId"]?.Value<string>() ?? "");
    }

    private async Task MarkPendingAsync(
        IConditionalDocumentStore store,
        JObject record,
        Exception exception,
        CancellationToken cancellationToken)
    {
        var pending = (JObject)record.DeepClone();
        pending["status"] = "pending";
        pending["leaseUntil"] = null;
        pending["lastErrorType"] = exception.GetType().Name;
        pending["updatedAt"] = _timeProvider.GetUtcNow().ToString("O");
        try
        {
            var etag = record["_etag"]?.Value<string>() ?? "";
            await store.TryReplaceAsync(DocumentContainers.ConsumerEventsContainer, pending, etag, cancellationToken);
        }
        catch (Exception updateException)
        {
            if (logger?.IsEnabled(LogLevel.Warning) == true)
                logger.LogWarning(updateException, "Could not release consumer claim for {Consumer} event {EventId}", record["consumer"], record["eventId"]);
        }
    }

    private async Task TryReplace(IConditionalDocumentStore store, JObject record, CancellationToken cancellationToken)
    {
        var etag = record["_etag"]?.Value<string>() ?? "";
        if (etag.Length > 0)
            await store.TryReplaceAsync(DocumentContainers.ConsumerEventsContainer, record, etag, cancellationToken);
    }

    private JObject NewRecord(string id, string consumer, string eventId, string? businessKey, DateTimeOffset now)
    {
        var record = new JObject
        {
            ["id"] = id,
            ["consumer"] = consumer,
            ["eventId"] = eventId,
            ["businessKey"] = businessKey,
            ["status"] = "processing",
            ["attempts"] = 1,
            ["leaseUntil"] = (now + _leaseDuration).ToString("O"),
            ["createdAt"] = now.ToString("O"),
            ["updatedAt"] = now.ToString("O"),
            ["retentionUntil"] = now.AddDays(RetentionDays).ToString("O"),
        };
        return record;
    }

    private async Task<bool> ExecuteFallbackAsync(
        string consumer,
        string eventId,
        string? businessKey,
        Func<CancellationToken, Task> handler,
        CancellationToken cancellationToken)
    {
        var id = DocumentId(consumer, eventId);
        var now = _timeProvider.GetUtcNow();
        var existing = await documents.GetAsync(DocumentContainers.ConsumerEventsContainer, id, consumer, cancellationToken);
        if (existing is not null && string.Equals(existing["status"]?.Value<string>(), "processed", StringComparison.Ordinal))
            return false;
        if (existing is not null)
        {
            var leaseUntil = ParseTime(existing["leaseUntil"]?.Value<string>());
            if (leaseUntil > now)
                throw new EventLeaseHeldException(consumer, eventId);
        }
        var attempts = (existing?["attempts"]?.Value<int>() ?? 0) + 1;
        if (attempts > maxAttempts)
            throw new ConsumerEventPoisonException(consumer, eventId, attempts);
        var record = NewRecord(id, consumer, eventId, businessKey, now);
        record["attempts"] = attempts;
        await documents.UpsertAsync(DocumentContainers.ConsumerEventsContainer, record, cancellationToken);
        try
        {
            await handler(cancellationToken);
        }
        catch (Exception exception)
        {
            record["status"] = "pending";
            record["leaseUntil"] = null;
            record["lastErrorType"] = exception.GetType().Name;
            record["updatedAt"] = _timeProvider.GetUtcNow().ToString("O");
            await documents.UpsertAsync(DocumentContainers.ConsumerEventsContainer, record, cancellationToken);
            throw;
        }
        record["status"] = "processed";
        record["leaseUntil"] = null;
        record["completedAt"] = _timeProvider.GetUtcNow().ToString("O");
        record["updatedAt"] = record["completedAt"];
        await documents.UpsertAsync(DocumentContainers.ConsumerEventsContainer, record, cancellationToken);
        return true;
    }

    private static DateTimeOffset? ParseTime(string? value) =>
        DateTimeOffset.TryParse(value, out var parsed) ? parsed : null;
}
