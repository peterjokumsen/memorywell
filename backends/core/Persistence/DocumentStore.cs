using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public interface IDocumentStore
{
    bool IsConfigured { get; }

    Task<JObject?> GetAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default
    );

    Task<IReadOnlyList<JObject>> ListAsync(
        string containerName,
        IReadOnlyDictionary<string, string>? filters = null,
        CancellationToken cancellationToken = default
    );

    Task UpsertAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default
    );

    Task DeleteAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default
    );
}

public interface IConditionalDocumentStore : IDocumentStore
{
    Task<bool> TryCreateAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default
    );

    Task<bool> TryReplaceAsync(
        string containerName,
        JObject document,
        string expectedEtag,
        CancellationToken cancellationToken = default
    );
}

public static class DocumentContainers
{
    public const string ChronicleIdPartitionKey = "/chronicleId";
    public const string ConsumerEventsContainer = "consumerEvents";

    public static readonly IReadOnlyDictionary<string, string> PartitionKeys = new Dictionary<
        string,
        string
    >(StringComparer.Ordinal)
    {
        ["households"] = "/id",
        ["chronicles"] = "/householdId",
        ["contributors"] = "/householdId",
        ["invites"] = "/householdId",
        ["prompts"] = ChronicleIdPartitionKey,
        ["memories"] = ChronicleIdPartitionKey,
        ["transcripts"] = ChronicleIdPartitionKey,
        ["flags"] = ChronicleIdPartitionKey,
        ["aliasHistory"] = ChronicleIdPartitionKey,
        ["digests"] = ChronicleIdPartitionKey,
        ["consumerEvents"] = "/consumer",
    };

    public static string PartitionKeyField(string containerName) =>
        PartitionKeys.TryGetValue(containerName, out var path)
            ? path.TrimStart('/')
            : throw new ArgumentOutOfRangeException(
                nameof(containerName),
                containerName,
                "Unknown container"
            );
}

public sealed class InMemoryDocumentStore : IConditionalDocumentStore
{
    private const string EtagField = "_etag";
    private readonly Lock _gate = new();
    private readonly Dictionary<string, List<JObject>> _items = new(StringComparer.Ordinal);

    public bool IsConfigured => true;

    public Task<JObject?> GetAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default
    )
    {
        lock (_gate)
        {
            var item = _items
                .GetValueOrDefault(containerName, [])
                .FirstOrDefault(candidate => candidate["id"]?.Value<string>() == id);
            return Task.FromResult<JObject?>(item is null ? null : (JObject)item.DeepClone());
        }
    }

    public Task<IReadOnlyList<JObject>> ListAsync(
        string containerName,
        IReadOnlyDictionary<string, string>? filters = null,
        CancellationToken cancellationToken = default
    )
    {
        lock (_gate)
        {
            var items = _items.GetValueOrDefault(containerName, []);
            var result = items
                .Where(item =>
                    filters is null
                    || filters.All(filter => item[filter.Key]?.Value<string>() == filter.Value)
                )
                .Select(item => (JObject)item.DeepClone())
                .ToArray();
            return Task.FromResult<IReadOnlyList<JObject>>(result);
        }
    }

    public Task UpsertAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default
    )
    {
        lock (_gate)
        {
            if (!_items.TryGetValue(containerName, out var items))
                _items[containerName] = items = [];
            var id = document["id"]?.Value<string>();
            var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
            if (index >= 0)
                items[index] = (JObject)document.DeepClone();
            else
                items.Add((JObject)document.DeepClone());
            return Task.CompletedTask;
        }
    }

    public Task DeleteAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default
    )
    {
        lock (_gate)
        {
            if (_items.TryGetValue(containerName, out var items))
                items.RemoveAll(item => item["id"]?.Value<string>() == id);
            return Task.CompletedTask;
        }
    }

    public Task<bool> TryCreateAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default
    )
    {
        lock (_gate)
        {
            if (!_items.TryGetValue(containerName, out var items))
                _items[containerName] = items = [];
            var id = document["id"]?.Value<string>();
            if (items.Any(item => item["id"]?.Value<string>() == id))
                return Task.FromResult(false);
            var copy = (JObject)document.DeepClone();
            copy[EtagField] = Guid.NewGuid().ToString("N");
            items.Add(copy);
            document[EtagField] = copy[EtagField]?.DeepClone();
            return Task.FromResult(true);
        }
    }

    public Task<bool> TryReplaceAsync(
        string containerName,
        JObject document,
        string expectedEtag,
        CancellationToken cancellationToken = default
    )
    {
        if (string.IsNullOrWhiteSpace(expectedEtag))
            return Task.FromResult(false);
        lock (_gate)
        {
            if (!_items.TryGetValue(containerName, out var items))
                return Task.FromResult(false);
            var id = document["id"]?.Value<string>();
            var index = items.FindIndex(item => item["id"]?.Value<string>() == id);
            if (index < 0)
                return Task.FromResult(false);
            if (
                !string.Equals(
                    items[index][EtagField]?.Value<string>(),
                    expectedEtag,
                    StringComparison.Ordinal
                )
            )
                return Task.FromResult(false);
            var copy = (JObject)document.DeepClone();
            copy[EtagField] = Guid.NewGuid().ToString("N");
            items[index] = copy;
            document[EtagField] = copy[EtagField]?.DeepClone();
            return Task.FromResult(true);
        }
    }
}
