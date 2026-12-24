using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

/// <summary>
/// In-memory store used by local tooling and E2E tests when the Cosmos emulator is unavailable.
/// </summary>
public sealed class InMemoryBffCosmosStore : IBffCosmosStore
{
    private readonly Lock _gate = new();
    private readonly Dictionary<string, List<JObject>> _items = new(StringComparer.Ordinal);

    public InMemoryBffCosmosStore()
    {
        SeedOwnerFromEnvironment();
    }

    public bool IsConfigured => true;

    public Task<IReadOnlyList<JObject>> ListAsync(
        string entity,
        IReadOnlyDictionary<string, string> filters,
        CancellationToken cancellationToken)
    {
        lock (_gate)
        {
            var items = _items.GetValueOrDefault(entity, []);
            var result = items
                .Where(item => filters.All(filter => item[filter.Key]?.Value<string>() == filter.Value))
                .Select(item => (JObject)item.DeepClone())
                .ToArray();
            return Task.FromResult<IReadOnlyList<JObject>>(result);
        }
    }

    public Task<JObject?> FindAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken)
    {
        lock (_gate)
        {
            var item = _items
                .GetValueOrDefault(entity, [])
                .FirstOrDefault(candidate => candidate["id"]?.Value<string>() == id);
            return Task.FromResult<JObject?>(item is null ? null : (JObject)item.DeepClone());
        }
    }

    public Task UpsertAsync(string entity, JObject document, CancellationToken cancellationToken)
    {
        lock (_gate)
        {
            if (!_items.TryGetValue(entity, out var items))
                _items[entity] = items = [];
            var id = document["id"]?.Value<string>();
            var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
            if (index >= 0)
                items[index] = (JObject)document.DeepClone();
            else
                items.Add((JObject)document.DeepClone());
            return Task.CompletedTask;
        }
    }

    public Task<bool> TryReplaceIfFieldEqualsAsync(
        string entity,
        JObject document,
        string field,
        string expectedValue,
        string? partitionKey,
        CancellationToken cancellationToken)
    {
        lock (_gate)
        {
            if (!_items.TryGetValue(entity, out var items))
                return Task.FromResult(false);
            var id = document["id"]?.Value<string>();
            var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
            if (index < 0
                || !string.Equals(
                    items[index][field]?.Value<string>(),
                    expectedValue,
                    StringComparison.Ordinal))
            {
                return Task.FromResult(false);
            }
            items[index] = (JObject)document.DeepClone();
            return Task.FromResult(true);
        }
    }

    public Task DeleteAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken)
    {
        lock (_gate)
        {
            if (_items.TryGetValue(entity, out var items))
                items.RemoveAll(item => item["id"]?.Value<string>() == id);
            return Task.CompletedTask;
        }
    }

    private void SeedOwnerFromEnvironment()
    {
        var provider = Environment.GetEnvironmentVariable("BFF_E2E_INITIAL_OWNER_PROVIDER");
        var userId = Environment.GetEnvironmentVariable("BFF_E2E_INITIAL_OWNER_USER_ID");
        if (string.IsNullOrWhiteSpace(provider) || string.IsNullOrWhiteSpace(userId))
            return;
        _items["instance"] =
        [
            new JObject
            {
                ["id"] = "owner",
                ["identityProvider"] = provider.Trim().ToLowerInvariant(),
                ["userId"] = userId.Trim(),
                ["status"] = "pending",
                ["schemaVersion"] = 1,
            },
        ];
    }
}
