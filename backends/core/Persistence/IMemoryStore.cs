namespace MemoryWell.Core.Persistence;

public interface IMemoryStore
{
    Task<MemoryDocument> UpsertAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    );

    Task<MemoryDocument?> GetAsync(
        string id,
        string? chronicleId,
        CancellationToken cancellationToken = default
    );

    Task<IReadOnlyList<MemoryDocument>> ListAsync(
        string chronicleId,
        CancellationToken cancellationToken = default
    );
}

public interface IMemoryMirror
{
    Task UpsertAsync(MemoryDocument memory, CancellationToken cancellationToken = default);
}

public interface IVectorMemoryStore
{
    Task<IReadOnlyList<MemoryDocument>> SearchAsync(
        string chronicleId,
        string contributorId,
        string? householdId,
        IReadOnlyList<float> embedding,
        int topK = 5,
        CancellationToken cancellationToken = default
    );
}

public interface IMemoryRepository
{
    Task<MemoryDocument> SaveAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    );

    Task<MemoryDocument?> GetAsync(
        string id,
        string? chronicleId = null,
        CancellationToken cancellationToken = default
    );

    Task<IReadOnlyList<MemoryDocument>> ListAsync(
        string chronicleId,
        CancellationToken cancellationToken = default
    );
}

/// <summary>
/// In-memory store for unit tests and local tooling without the Cosmos
/// emulator. Production registrations use <see cref="CosmosMemoryStore"/>.
/// </summary>
public sealed class InMemoryMemoryStore : IMemoryStore
{
    private readonly Lock _gate = new();
    private readonly Dictionary<string, MemoryDocument> _items = new(StringComparer.Ordinal);

    public Task<MemoryDocument> UpsertAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    )
    {
        lock (_gate)
        {
            _items[memory.Id] = Clone(memory);
            return Task.FromResult(Clone(memory));
        }
    }

    public Task<MemoryDocument?> GetAsync(
        string id,
        string? chronicleId,
        CancellationToken cancellationToken = default
    )
    {
        lock (_gate)
        {
            if (!_items.TryGetValue(id, out var memory))
                return Task.FromResult<MemoryDocument?>(null);
            if (chronicleId is not null && memory.ChronicleId != chronicleId)
                return Task.FromResult<MemoryDocument?>(null);
            return Task.FromResult<MemoryDocument?>(Clone(memory));
        }
    }

    public Task<IReadOnlyList<MemoryDocument>> ListAsync(
        string chronicleId,
        CancellationToken cancellationToken = default
    )
    {
        lock (_gate)
        {
            var result = _items
                .Values.Where(memory => memory.ChronicleId == chronicleId && !memory.IsDeleted)
                .Select(Clone)
                .ToArray();
            return Task.FromResult<IReadOnlyList<MemoryDocument>>(result);
        }
    }

    private static MemoryDocument Clone(MemoryDocument memory) =>
        new()
        {
            Id = memory.Id,
            HouseholdId = memory.HouseholdId,
            ChronicleId = memory.ChronicleId,
            ContributorId = memory.ContributorId,
            AliasAtWriteTime = memory.AliasAtWriteTime,
            AuthorAlias = memory.AuthorAlias,
            AuthorName = memory.AuthorName,
            AuthorRelation = memory.AuthorRelation,
            Body = memory.Body,
            Text = memory.Text,
            Topic = memory.Topic,
            Milestone = memory.Milestone,
            MilestoneChapter = memory.MilestoneChapter,
            Date = memory.Date,
            AliasChangeRequested = memory.AliasChangeRequested,
            RequestedAlias = memory.RequestedAlias,
            Embedding = memory.Embedding is null ? null : [.. memory.Embedding],
            PromptId = memory.PromptId,
            ParentMemoryId = memory.ParentMemoryId,
            TurnCount = memory.TurnCount,
            ConversationId = memory.ConversationId,
            IsDeleted = memory.IsDeleted,
            IsPrivate = memory.IsPrivate,
            CreatedAt = memory.CreatedAt,
            UpdatedAt = memory.UpdatedAt,
            ChangeFeedProcessed = memory.ChangeFeedProcessed,
            GuardianStatus = memory.GuardianStatus,
            GuardianFlagId = memory.GuardianFlagId,
        };
}

public sealed class InMemoryMemoryMirror : IMemoryMirror
{
    private readonly Lock _gate = new();
    private readonly Dictionary<string, MemoryDocument> _items = new(StringComparer.Ordinal);

    public IReadOnlyCollection<MemoryDocument> GetDocuments()
    {
        lock (_gate)
        {
            return _items.Values.ToArray();
        }
    }

    public Task UpsertAsync(MemoryDocument memory, CancellationToken cancellationToken = default)
    {
        lock (_gate)
        {
            _items[memory.Id] = memory;
            return Task.CompletedTask;
        }
    }
}

public sealed class MemoryRepository : IMemoryRepository
{
    private readonly IMemoryStore _store;
    private readonly IMemoryMirror _mirror;
    private readonly int _attempts;
    private readonly TimeSpan _retryDelay;

    public MemoryRepository(
        IMemoryStore store,
        IMemoryMirror mirror,
        int attempts = 3,
        TimeSpan? retryDelay = null
    )
    {
        _store = store;
        _mirror = mirror;
        _attempts = Math.Max(1, attempts);
        _retryDelay = retryDelay ?? TimeSpan.FromMilliseconds(50);
    }

    public async Task<MemoryDocument> SaveAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    )
    {
        Exception? lastError = null;
        for (var attempt = 1; attempt <= _attempts; attempt++)
        {
            try
            {
                var saved = await _store.UpsertAsync(memory, cancellationToken);
                await _mirror.UpsertAsync(saved, cancellationToken);
                return saved;
            }
            catch (Exception exception)
                when (exception is not OperationCanceledException && attempt < _attempts)
            {
                lastError = exception;
                await Task.Delay(_retryDelay, cancellationToken);
            }
        }

        throw lastError ?? new InvalidOperationException("Memory persistence failed.");
    }

    public Task<MemoryDocument?> GetAsync(
        string id,
        string? chronicleId = null,
        CancellationToken cancellationToken = default
    ) => _store.GetAsync(id, chronicleId, cancellationToken);

    public Task<IReadOnlyList<MemoryDocument>> ListAsync(
        string chronicleId,
        CancellationToken cancellationToken = default
    ) => _store.ListAsync(chronicleId, cancellationToken);
}
