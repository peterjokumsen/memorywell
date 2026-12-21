using Microsoft.Azure.Cosmos;
using Microsoft.Extensions.Configuration;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public interface IDocumentStore
{
    bool IsConfigured { get; }

    Task<JObject?> GetAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default);

    Task<IReadOnlyList<JObject>> ListAsync(
        string containerName,
        IReadOnlyDictionary<string, string>? filters = null,
        CancellationToken cancellationToken = default);

    Task UpsertAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default);
}

public static class DocumentContainers
{
    public static readonly IReadOnlyDictionary<string, string> PartitionKeys =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["households"] = "/id",
            ["chronicles"] = "/householdId",
            ["contributors"] = "/householdId",
            ["invites"] = "/householdId",
            ["prompts"] = "/chronicleId",
            ["memories"] = "/chronicleId",
            ["transcripts"] = "/chronicleId",
            ["flags"] = "/chronicleId",
            ["aliasHistory"] = "/chronicleId",
            ["digests"] = "/chronicleId",
        };

    public static string PartitionKeyField(string containerName) =>
        PartitionKeys.TryGetValue(containerName, out var path)
            ? path.TrimStart('/')
            : throw new ArgumentOutOfRangeException(nameof(containerName), containerName, "Unknown container");
}

public sealed class InMemoryDocumentStore : IDocumentStore
{
    private readonly Lock _gate = new();
    private readonly Dictionary<string, List<JObject>> _items = new(StringComparer.Ordinal);

    public bool IsConfigured => true;

    public Task<JObject?> GetAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default)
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
        CancellationToken cancellationToken = default)
    {
        lock (_gate)
        {
            var items = _items.GetValueOrDefault(containerName, []);
            var result = items
                .Where(item => filters is null
                    || filters.All(filter => item[filter.Key]?.Value<string>() == filter.Value))
                .Select(item => (JObject)item.DeepClone())
                .ToArray();
            return Task.FromResult<IReadOnlyList<JObject>>(result);
        }
    }

    public Task UpsertAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default)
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
}

public sealed class CosmosDocumentStore : IDocumentStore, IDisposable
{
    private readonly CosmosClient? _client;
    private readonly string _databaseName;

    public CosmosDocumentStore(IConfiguration configuration)
    {
        _client = CosmosConfiguration.CreateClient(configuration);
        _databaseName = CosmosConfiguration.DatabaseName(configuration);
    }

    public bool IsConfigured => _client is not null;

    public async Task<JObject?> GetAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default)
    {
        var container = await GetContainerAsync(containerName, cancellationToken);
        if (!string.IsNullOrWhiteSpace(partitionKey))
        {
            try
            {
                var response = await container.ReadItemAsync<JObject>(
                    id,
                    new PartitionKey(partitionKey),
                    cancellationToken: cancellationToken);
                return response.Resource;
            }
            catch (CosmosException exception) when (exception.StatusCode == System.Net.HttpStatusCode.NotFound)
            {
                return null;
            }
        }

        var query = new QueryDefinition("SELECT * FROM c WHERE c.id = @id").WithParameter("@id", id);
        using var iterator = container.GetItemQueryIterator<JObject>(query);
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            var first = page.FirstOrDefault();
            if (first is not null)
                return first;
        }

        return null;
    }

    public async Task<IReadOnlyList<JObject>> ListAsync(
        string containerName,
        IReadOnlyDictionary<string, string>? filters = null,
        CancellationToken cancellationToken = default)
    {
        var container = await GetContainerAsync(containerName, cancellationToken);
        var conditions = filters?.Keys.Select(field => $"c.{field} = @{field}").ToArray() ?? [];
        var query = new QueryDefinition(
            conditions.Length == 0
                ? "SELECT * FROM c"
                : $"SELECT * FROM c WHERE {string.Join(" AND ", conditions)}");
        if (filters is not null)
        {
            foreach (var filter in filters)
                query.WithParameter($"@{filter.Key}", filter.Value);
        }

        var results = new List<JObject>();
        using var iterator = container.GetItemQueryIterator<JObject>(query);
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            results.AddRange(page);
        }

        return results;
    }

    public async Task UpsertAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default)
    {
        var container = await GetContainerAsync(containerName, cancellationToken);
        var keyField = DocumentContainers.PartitionKeyField(containerName);
        var partitionKey = document[keyField]?.Value<string>() ?? "";
        await container.UpsertItemAsync(
            document,
            new PartitionKey(partitionKey),
            cancellationToken: cancellationToken);
    }

    public void Dispose() => _client?.Dispose();

    private async Task<Container> GetContainerAsync(
        string containerName,
        CancellationToken cancellationToken)
    {
        if (_client is null)
            throw new InvalidOperationException("Cosmos not configured");
        var partitionKeyPath = DocumentContainers.PartitionKeys.TryGetValue(containerName, out var path)
            ? path
            : throw new ArgumentOutOfRangeException(nameof(containerName), containerName, "Unknown container");
        var database = await _client.CreateDatabaseIfNotExistsAsync(
            _databaseName,
            cancellationToken: cancellationToken);
        var response = await database.Database.CreateContainerIfNotExistsAsync(
            new ContainerProperties(containerName, partitionKeyPath),
            cancellationToken: cancellationToken);
        return response.Container;
    }
}
