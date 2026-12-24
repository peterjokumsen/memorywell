using MemoryWell.Core.Persistence;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Tests;

public sealed class ConsumerEventLedgerTests
{
    private sealed class ManualTimeProvider(DateTimeOffset now) : TimeProvider
    {
        public DateTimeOffset Now { get; private set; } = now;

        public override DateTimeOffset GetUtcNow() => Now;

        public void Advance(TimeSpan duration) => Now += duration;
    }

    private static readonly DateTimeOffset Start = new(2026, 12, 23, 8, 0, 0, TimeSpan.Zero);

    [Fact]
    public async Task ProcessedEventIsSkippedOnDuplicateDelivery()
    {
        var documents = new InMemoryDocumentStore();
        var ledger = new ConsumerEventLedger(documents, new ManualTimeProvider(Start));
        var calls = 0;

        var first = await ledger.ExecuteOnceAsync("memory-writer", "evt-1", "memory:m1", _ =>
        {
            calls++;
            return Task.CompletedTask;
        });
        var duplicate = await ledger.ExecuteOnceAsync("memory-writer", "evt-1", "memory:m1", _ =>
        {
            calls++;
            return Task.CompletedTask;
        });

        Assert.True(first);
        Assert.False(duplicate);
        Assert.Equal(1, calls);
        var stored = await documents.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            ConsumerEventLedger.DocumentId("memory-writer", "evt-1"),
            "memory-writer"
        );
        Assert.Equal("processed", stored?["status"]?.Value<string>());
        Assert.Equal("memory:m1", stored?["businessKey"]?.Value<string>());
        Assert.Equal(1, stored?["attempts"]?.Value<int>());
    }

    [Fact]
    public async Task SameEventIdIsIndependentPerConsumer()
    {
        var documents = new InMemoryDocumentStore();
        var ledger = new ConsumerEventLedger(documents, new ManualTimeProvider(Start));
        var calls = 0;

        await ledger.ExecuteOnceAsync("memory-writer", "evt-1", "memory:m1", _ =>
        {
            calls++;
            return Task.CompletedTask;
        });
        await ledger.ExecuteOnceAsync("guardian-review", "evt-1", "memory:m1", _ =>
        {
            calls++;
            return Task.CompletedTask;
        });

        Assert.Equal(2, calls);
        Assert.Equal(
            2,
            (await documents.ListAsync(DocumentContainers.ConsumerEventsContainer)).Count
        );
    }

    [Fact]
    public async Task FailedHandlerReleasesClaimAndRetriesWithBoundedAttempts()
    {
        var documents = new InMemoryDocumentStore();
        var ledger = new ConsumerEventLedger(
            documents,
            new ManualTimeProvider(Start),
            maxAttempts: 2
        );
        var calls = 0;

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            ledger.ExecuteOnceAsync("memory-writer", "evt-fail", "memory:m1", _ =>
            {
                calls++;
                throw new InvalidOperationException("transient");
            })
        );

        var pending = await documents.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            ConsumerEventLedger.DocumentId("memory-writer", "evt-fail"),
            "memory-writer"
        );
        Assert.Equal("pending", pending?["status"]?.Value<string>());
        Assert.Equal("InvalidOperationException", pending?["lastErrorType"]?.Value<string>());

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            ledger.ExecuteOnceAsync("memory-writer", "evt-fail", "memory:m1", _ =>
            {
                calls++;
                throw new InvalidOperationException("still failing");
            })
        );

        await Assert.ThrowsAsync<ConsumerEventPoisonException>(() =>
            ledger.ExecuteOnceAsync("memory-writer", "evt-fail", "memory:m1", _ =>
            {
                calls++;
                return Task.CompletedTask;
            })
        );
        await Assert.ThrowsAsync<ConsumerEventPoisonException>(() =>
            ledger.ExecuteOnceAsync("memory-writer", "evt-fail", "memory:m1", _ =>
            {
                calls++;
                return Task.CompletedTask;
            })
        );

        Assert.Equal(2, calls);
        var poisoned = await documents.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            ConsumerEventLedger.DocumentId("memory-writer", "evt-fail"),
            "memory-writer"
        );
        Assert.Equal("poisoned", poisoned?["status"]?.Value<string>());
        Assert.Equal(3, poisoned?["attempts"]?.Value<int>());
    }

    [Fact]
    public async Task RetryAfterFailureEventuallySucceeds()
    {
        var documents = new InMemoryDocumentStore();
        var ledger = new ConsumerEventLedger(documents, new ManualTimeProvider(Start));
        var calls = 0;

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            ledger.ExecuteOnceAsync("memory-writer", "evt-retry", "memory:m1", _ =>
            {
                calls++;
                throw new InvalidOperationException("first");
            })
        );

        var committed = await ledger.ExecuteOnceAsync(
            "memory-writer",
            "evt-retry",
            "memory:m1",
            _ =>
            {
                calls++;
                return Task.CompletedTask;
            }
        );

        Assert.True(committed);
        Assert.Equal(2, calls);
    }

    [Fact]
    public async Task StaleProcessingLeaseIsReclaimedAfterExpiry()
    {
        var documents = new InMemoryDocumentStore();
        var time = new ManualTimeProvider(Start);
        var ledger = new ConsumerEventLedger(documents, time, TimeSpan.FromMinutes(1));
        var id = ConsumerEventLedger.DocumentId("memory-writer", "evt-stale");
        var stale = new JObject
        {
            ["id"] = id,
            ["consumer"] = "memory-writer",
            ["eventId"] = "evt-stale",
            ["status"] = "processing",
            ["attempts"] = 1,
            ["leaseUntil"] = Start.AddMinutes(-1).ToString("O"),
        };
        Assert.True(
            await documents.TryCreateAsync(DocumentContainers.ConsumerEventsContainer, stale)
        );
        var calls = 0;

        var executed = await ledger.ExecuteOnceAsync("memory-writer", "evt-stale", "memory:m1", _ =>
        {
            calls++;
            return Task.CompletedTask;
        });

        Assert.True(executed);
        Assert.Equal(1, calls);
        var stored = await documents.GetAsync(
            DocumentContainers.ConsumerEventsContainer,
            id,
            "memory-writer"
        );
        Assert.Equal("processed", stored?["status"]?.Value<string>());
        Assert.Equal(2, stored?["attempts"]?.Value<int>());
    }

    [Fact]
    public async Task ConcurrentDeliveryIsRejectedWhileLeaseIsHeld()
    {
        var documents = new InMemoryDocumentStore();
        var ledger = new ConsumerEventLedger(documents, new ManualTimeProvider(Start));
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var calls = 0;

        var first = ledger.ExecuteOnceAsync("memory-writer", "evt-race", "memory:m1", async token =>
        {
            Interlocked.Increment(ref calls);
            started.SetResult();
            await release.Task.WaitAsync(token);
        });
        await started.Task.WaitAsync(TimeSpan.FromSeconds(5));

        await Assert.ThrowsAsync<EventLeaseHeldException>(() =>
            ledger.ExecuteOnceAsync("memory-writer", "evt-race", "memory:m1", _ =>
            {
                Interlocked.Increment(ref calls);
                return Task.CompletedTask;
            })
        );

        release.SetResult();
        Assert.True(await first);
        Assert.Equal(1, calls);
    }

    private sealed class BasicDocumentStore(InMemoryDocumentStore inner) : IDocumentStore
    {
        public bool IsConfigured => inner.IsConfigured;

        public Task<JObject?> GetAsync(
            string containerName,
            string id,
            string? partitionKey = null,
            CancellationToken cancellationToken = default
        ) => inner.GetAsync(containerName, id, partitionKey, cancellationToken);

        public Task<IReadOnlyList<JObject>> ListAsync(
            string containerName,
            IReadOnlyDictionary<string, string>? filters = null,
            CancellationToken cancellationToken = default
        ) => inner.ListAsync(containerName, filters, cancellationToken);

        public Task UpsertAsync(
            string containerName,
            JObject document,
            CancellationToken cancellationToken = default
        ) => inner.UpsertAsync(containerName, document, cancellationToken);

        public Task DeleteAsync(
            string containerName,
            string id,
            string? partitionKey = null,
            CancellationToken cancellationToken = default
        ) => inner.DeleteAsync(containerName, id, partitionKey, cancellationToken);
    }

    [Fact]
    public async Task BasicDocumentStoreFallbackSupportsClaimRetryDuplicateAndActiveLease()
    {
        var inner = new InMemoryDocumentStore();
        var store = new BasicDocumentStore(inner);
        var time = new ManualTimeProvider(Start);
        var ledger = new ConsumerEventLedger(store, time, maxAttempts: 2);
        var calls = 0;

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            ledger.ExecuteOnceAsync("memory-writer", "evt-basic", "memory:m1", _ =>
            {
                calls++;
                throw new InvalidOperationException("first");
            })
        );
        Assert.True(await ledger.ExecuteOnceAsync("memory-writer", "evt-basic", "memory:m1", _ =>
            {
                calls++;
                return Task.CompletedTask;
            }));
        Assert.False(await ledger.ExecuteOnceAsync("memory-writer", "evt-basic", "memory:m1", _ =>
            {
                calls++;
                return Task.CompletedTask;
            }));

        var leased = new JObject
        {
            ["id"] = ConsumerEventLedger.DocumentId("memory-writer", "evt-leased"),
            ["consumer"] = "memory-writer",
            ["eventId"] = "evt-leased",
            ["status"] = "processing",
            ["attempts"] = 1,
            ["leaseUntil"] = Start.AddMinutes(5).ToString("O"),
        };
        await inner.TryCreateAsync(DocumentContainers.ConsumerEventsContainer, leased);
        await Assert.ThrowsAsync<EventLeaseHeldException>(() =>
            ledger.ExecuteOnceAsync("memory-writer", "evt-leased", "memory:m2", _ =>
            {
                calls++;
                return Task.CompletedTask;
            })
        );
        Assert.Equal(2, calls);
    }
}
