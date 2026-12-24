using MemoryWell.Core.Persistence;
using Microsoft.Azure.Cosmos;
using Microsoft.Extensions.Configuration;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Bff.Services;

public sealed class CosmosEntityStore : IBffCosmosStore, IDisposable
{
    private const string ChronicleIdPath = "/chronicleId";
    private static readonly Dictionary<string, string> PartitionKeyPaths = new Dictionary<
        string,
        string
    >(StringComparer.Ordinal)
    {
        ["households"] = "/id",
        ["instance"] = "/id",
        ["chronicles"] = "/householdId",
        ["contributors"] = "/householdId",
        ["invites"] = "/householdId",
        ["prompts"] = ChronicleIdPath,
        ["memories"] = ChronicleIdPath,
        ["transcripts"] = ChronicleIdPath,
        ["flags"] = ChronicleIdPath,
        ["aliasHistory"] = ChronicleIdPath,
        ["digests"] = ChronicleIdPath,
    };

    private readonly CosmosClient? _client;
    private readonly string _databaseName;

    public CosmosEntityStore(IConfiguration configuration)
    {
        _databaseName = CosmosConfiguration.DatabaseName(configuration);
        _client = CosmosConfiguration.CreateClient(configuration);
    }

    public bool IsConfigured => _client is not null;

    public async Task<bool> IsReadyAsync(CancellationToken cancellationToken = default)
    {
        if (_client is null)
            return false;
        try
        {
            await _client.ReadAccountAsync().WaitAsync(cancellationToken);
            return true;
        }
        catch (Exception) when (!cancellationToken.IsCancellationRequested)
        {
            return false;
        }
    }

    public async Task<IReadOnlyList<JObject>> ListAsync(
        string entity,
        IReadOnlyDictionary<string, string> filters,
        CancellationToken cancellationToken
    )
    {
        var container = await GetContainerAsync(entity, cancellationToken);
        var conditions = filters.Keys.Select(field => $"c.{field} = @{field}").ToArray();
        var query = new QueryDefinition(
            conditions.Length == 0
                ? "SELECT * FROM c"
                : $"SELECT * FROM c WHERE {string.Join(" AND ", conditions)}"
        );
        foreach (var filter in filters)
            query.WithParameter($"@{filter.Key}", filter.Value);

        var results = new List<JObject>();
        using var iterator = container.GetItemQueryIterator<JObject>(
            query,
            requestOptions: new QueryRequestOptions { MaxConcurrency = -1 }
        );
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            results.AddRange(page);
        }

        return results;
    }

    public async Task<JObject?> FindAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    )
    {
        var container = await GetContainerAsync(entity, cancellationToken);
        if (!string.IsNullOrWhiteSpace(partitionKey))
        {
            try
            {
                var response = await container.ReadItemAsync<JObject>(
                    id,
                    new PartitionKey(partitionKey),
                    cancellationToken: cancellationToken
                );
                return response.Resource;
            }
            catch (CosmosException exception)
                when (exception.StatusCode == System.Net.HttpStatusCode.NotFound)
            {
                // A supplied partition key is authoritative; never fall back to reading the id from another partition.
                return null;
            }
        }

        var query = new QueryDefinition("SELECT * FROM c WHERE c.id = @id").WithParameter(
            "@id",
            id
        );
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

    public async Task UpsertAsync(
        string entity,
        JObject document,
        CancellationToken cancellationToken
    )
    {
        var container = await GetContainerAsync(entity, cancellationToken);
        var keyField = PartitionKeyPaths.TryGetValue(entity, out var partitionPath)
            ? partitionPath.TrimStart('/')
            : BffEntities.Get(entity).PartitionKeyField;
        var keyValue =
            keyField == "id"
                ? document["id"]?.Value<string>()
                : document[keyField]?.Value<string>();
        await container.UpsertItemAsync(
            document,
            new PartitionKey(keyValue),
            cancellationToken: cancellationToken
        );
    }

    public async Task<BffVersionedDocument?> FindVersionedAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    )
    {
        var container = await GetContainerAsync(entity, cancellationToken);
        if (!string.IsNullOrWhiteSpace(partitionKey))
        {
            try
            {
                var response = await container.ReadItemAsync<JObject>(
                    id,
                    new PartitionKey(partitionKey),
                    cancellationToken: cancellationToken
                );
                return new BffVersionedDocument(
                    (JObject)response.Resource.DeepClone(),
                    response.ETag
                );
            }
            catch (CosmosException exception)
                when (exception.StatusCode == System.Net.HttpStatusCode.NotFound)
            {
                // A supplied partition key is authoritative; never resolve a version from another partition.
                return null;
            }
        }

        var query = new QueryDefinition("SELECT * FROM c WHERE c.id = @id").WithParameter(
            "@id",
            id
        );
        using var iterator = container.GetItemQueryIterator<JObject>(query);
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            var first = page.FirstOrDefault();
            if (first is not null)
            {
                var version = first["_etag"]?.Value<string>() ?? string.Empty;
                return new BffVersionedDocument((JObject)first.DeepClone(), version);
            }
        }

        return null;
    }

    public async Task<BffVersionedDocument?> ReplaceIfVersionAsync(
        string entity,
        JObject document,
        string expectedVersion,
        CancellationToken cancellationToken
    )
    {
        if (string.IsNullOrWhiteSpace(expectedVersion))
            return null;
        var container = await GetContainerAsync(entity, cancellationToken);
        var id = document["id"]?.Value<string>();
        if (string.IsNullOrWhiteSpace(id))
            throw new ArgumentException("Document id is required.", nameof(document));
        var keyField = PartitionKeyPaths.TryGetValue(entity, out var partitionPath)
            ? partitionPath.TrimStart('/')
            : BffEntities.Get(entity).PartitionKeyField;
        var keyValue = keyField == "id" ? id : document[keyField]?.Value<string>();
        try
        {
            var response = await container.ReplaceItemAsync(
                document,
                id,
                new PartitionKey(keyValue),
                new ItemRequestOptions { IfMatchEtag = expectedVersion },
                cancellationToken
            );
            return new BffVersionedDocument((JObject)document.DeepClone(), response.ETag);
        }
        catch (CosmosException exception)
            when (exception.StatusCode
                    is System.Net.HttpStatusCode.NotFound
                        or System.Net.HttpStatusCode.PreconditionFailed
                        or System.Net.HttpStatusCode.Conflict
            )
        {
            return null;
        }
    }

    public async Task DeleteAsync(
        string entity,
        string id,
        string? partitionKey,
        CancellationToken cancellationToken
    )
    {
        var container = await GetContainerAsync(entity, cancellationToken);
        if (string.IsNullOrWhiteSpace(partitionKey))
            throw new ArgumentException(
                "Partition key is required for delete.",
                nameof(partitionKey)
            );
        try
        {
            await container.DeleteItemAsync<JObject>(
                id,
                new PartitionKey(partitionKey),
                cancellationToken: cancellationToken
            );
        }
        catch (CosmosException exception)
            when (exception.StatusCode == System.Net.HttpStatusCode.NotFound)
        {
            // Deleting an absent document is already the desired end state.
        }
    }

    public async Task<bool> DeleteIfVersionAsync(
        string entity,
        string id,
        string? partitionKey,
        string expectedVersion,
        CancellationToken cancellationToken
    )
    {
        if (string.IsNullOrWhiteSpace(expectedVersion))
            return false;
        var container = await GetContainerAsync(entity, cancellationToken);
        if (string.IsNullOrWhiteSpace(partitionKey))
            throw new ArgumentException(
                "Partition key is required for delete.",
                nameof(partitionKey)
            );
        try
        {
            await container.DeleteItemAsync<JObject>(
                id,
                new PartitionKey(partitionKey),
                new ItemRequestOptions { IfMatchEtag = expectedVersion },
                cancellationToken
            );
            return true;
        }
        catch (CosmosException exception)
            when (exception.StatusCode
                    is System.Net.HttpStatusCode.NotFound
                        or System.Net.HttpStatusCode.PreconditionFailed
                        or System.Net.HttpStatusCode.Conflict
            )
        {
            return false;
        }
    }

    public void Dispose() => _client?.Dispose();

    private async Task<Container> GetContainerAsync(
        string entity,
        CancellationToken cancellationToken
    )
    {
        if (_client is null)
            throw new InvalidOperationException("Cosmos not configured");
        if (!PartitionKeyPaths.TryGetValue(entity, out var partitionKeyPath))
            throw new ArgumentOutOfRangeException(nameof(entity), entity, "Unknown entity");

        var database = await _client.CreateDatabaseIfNotExistsAsync(
            _databaseName,
            cancellationToken: cancellationToken
        );
        var container = await database.Database.CreateContainerIfNotExistsAsync(
            new ContainerProperties(entity, partitionKeyPath),
            cancellationToken: cancellationToken
        );
        return container.Container;
    }
}
