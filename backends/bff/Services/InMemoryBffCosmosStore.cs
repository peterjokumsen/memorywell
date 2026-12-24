using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

/// <summary>
/// In-memory store used by local tooling and E2E tests when the Cosmos emulator is unavailable.
/// </summary>
public sealed class InMemoryBffCosmosStore : IBffCosmosStore
{
    private readonly Lock _gate = new();
    private readonly Dictionary<string, List<JObject>> _items = new(StringComparer.Ordinal);
    private readonly Dictionary<string, long> _versions = new(StringComparer.Ordinal);

    public InMemoryBffCosmosStore()
    {
        SeedOwnerFromEnvironment();
    }

    public bool IsConfigured => true;

    public Task<IReadOnlyList<JObject>> ListAsync(
        string entity,
        IReadOnlyDictionary<string, string> filters,
        CancellationToken cancellationToken
    )
    {
        lock (_gate)
        {
            var items = _items.GetValueOrDefault(entity, []);
            var result = items
                .Where(item =>
                    filters.All(filter => item[filter.Key]?.Value<string>() == filter.Value)
                )
                .Select(item => (JObject)item.DeepClone())
                .ToArray();
            return Task.FromResult<IReadOnlyList<JObject>>(result);
        }
    }

    public Task<JObject?> FindAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    )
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
            var id = document["id"]?.Value<string>() ?? string.Empty;
            var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
            if (index >= 0)
                items[index] = (JObject)document.DeepClone();
            else
                items.Add((JObject)document.DeepClone());
            TouchVersion(entity, id);
            return Task.CompletedTask;
        }
    }

    public Task<BffVersionedDocument?> FindVersionedAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    )
    {
        lock (_gate)
        {
            var item = _items
                .GetValueOrDefault(entity, [])
                .FirstOrDefault(candidate => candidate["id"]?.Value<string>() == id);
            if (item is null)
                return Task.FromResult<BffVersionedDocument?>(null);
            var version = CurrentVersion(entity, id);
            return Task.FromResult<BffVersionedDocument?>(
                new BffVersionedDocument((JObject)item.DeepClone(), version)
            );
        }
    }

    public Task<BffVersionedDocument?> ReplaceIfVersionAsync(
        string entity,
        JObject document,
        string expectedVersion,
        CancellationToken cancellationToken
    )
    {
        lock (_gate)
        {
            if (!_items.TryGetValue(entity, out var items))
                return Task.FromResult<BffVersionedDocument?>(null);
            var id = document["id"]?.Value<string>() ?? string.Empty;
            var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
            if (
                index < 0
                || !string.Equals(
                    CurrentVersion(entity, id),
                    expectedVersion,
                    StringComparison.Ordinal
                )
            )
            {
                return Task.FromResult<BffVersionedDocument?>(null);
            }
            var cloned = (JObject)document.DeepClone();
            items[index] = cloned;
            var version = TouchVersion(entity, id);
            return Task.FromResult<BffVersionedDocument?>(
                new BffVersionedDocument((JObject)cloned.DeepClone(), version)
            );
        }
    }

    public Task DeleteAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    )
    {
        lock (_gate)
        {
            if (_items.TryGetValue(entity, out var items))
                items.RemoveAll(item => item["id"]?.Value<string>() == id);
            _versions.Remove(VersionKey(entity, id));
            return Task.CompletedTask;
        }
    }

    public Task<bool> DeleteIfVersionAsync(
        string entity,
        string id,
        string? partitionKey,
        string expectedVersion,
        CancellationToken cancellationToken
    )
    {
        lock (_gate)
        {
            if (
                string.IsNullOrWhiteSpace(expectedVersion)
                || !_items.TryGetValue(entity, out var items)
            )
            {
                return Task.FromResult(false);
            }
            var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
            if (
                index < 0
                || !string.Equals(
                    CurrentVersion(entity, id),
                    expectedVersion,
                    StringComparison.Ordinal
                )
            )
            {
                return Task.FromResult(false);
            }
            items.RemoveAt(index);
            _versions.Remove(VersionKey(entity, id));
            return Task.FromResult(true);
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
        _versions[VersionKey("instance", "owner")] = 1;
    }

    private static string VersionKey(string entity, string id) => entity + "\u001f" + id;

    private string CurrentVersion(string entity, string id) =>
        _versions.TryGetValue(VersionKey(entity, id), out var version)
            ? version.ToString(System.Globalization.CultureInfo.InvariantCulture)
            : "1";

    private string TouchVersion(string entity, string id)
    {
        var key = VersionKey(entity, id);
        var next = _versions.TryGetValue(key, out var version) ? version + 1 : 1;
        _versions[key] = next;
        return next.ToString(System.Globalization.CultureInfo.InvariantCulture);
    }
}
