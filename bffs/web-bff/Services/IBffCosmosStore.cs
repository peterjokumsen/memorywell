using Newtonsoft.Json.Linq;

namespace MemoryWell.WebBff.Services;

public interface IBffCosmosStore
{
    bool IsConfigured { get; }

    Task<IReadOnlyList<JObject>> ListAsync(
        string entity,
        IReadOnlyDictionary<string, string> filters,
        CancellationToken cancellationToken);

    Task<JObject?> FindAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken);

    Task UpsertAsync(
        string entity,
        JObject document,
        CancellationToken cancellationToken);
}
