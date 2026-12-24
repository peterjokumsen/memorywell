using MemoryWell.Core.Persistence;

namespace MemoryWell.Core.Agents;

public interface IMemoryRetriever
{
    Task<IReadOnlyList<string>> RetrieveAsync(
        string chronicleId,
        string contributorId,
        string query,
        int topK = 5,
        string? householdId = null,
        CancellationToken cancellationToken = default
    );
}

public sealed class RagMemoryRetriever(
    IMemoryRepository repository,
    IEmbeddingClient embeddingClient
) : IMemoryRetriever
{
    public Task<IReadOnlyList<string>> RetrieveAsync(
        string chronicleId,
        string contributorId,
        string query,
        int topK = 5,
        string? householdId = null,
        CancellationToken cancellationToken = default
    ) =>
        Rag.RetrieveScopedByTextAsync(
            repository,
            embeddingClient,
            new RagScope(chronicleId, contributorId, householdId),
            query,
            topK,
            cancellationToken
        );
}

public sealed class PromptContextService(IMemoryRetriever retriever)
{
    public async Task<PromptContext> EnrichAsync(
        PromptContext context,
        CancellationToken cancellationToken = default
    )
    {
        if (context.Memories is { Count: > 0 })
            return context;

        var query = string.IsNullOrWhiteSpace(context.NewMemory)
            ? "Ask a warm check-in question about a family memory"
            : context.NewMemory;
        using var scope = AiCallContext.Begin(context.ChronicleId, "rag");
        var memories = await retriever.RetrieveAsync(
            context.ChronicleId,
            context.ContributorId,
            query,
            5,
            context.HouseholdId,
            cancellationToken
        );
        return context with { Memories = memories };
    }
}
