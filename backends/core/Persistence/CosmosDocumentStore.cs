using Microsoft.Azure.Cosmos;
using Microsoft.Extensions.Configuration;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Core.Persistence;

public sealed class CosmosDocumentStore : IConditionalDocumentStore, IDisposable
{
    private const string EtagField = "_etag";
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
        CancellationToken cancellationToken = default
    )
    {
        var container = await GetContainerAsync(containerName, cancellationToken);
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

    public async Task<IReadOnlyList<JObject>> ListAsync(
        string containerName,
        IReadOnlyDictionary<string, string>? filters = null,
        CancellationToken cancellationToken = default
    )
    {
        var container = await GetContainerAsync(containerName, cancellationToken);
        var conditions = filters?.Keys.Select(field => $"c.{field} = @{field}").ToArray() ?? [];
        var query = new QueryDefinition(
            conditions.Length == 0
                ? "SELECT * FROM c"
                : $"SELECT * FROM c WHERE {string.Join(" AND ", conditions)}"
        );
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
        CancellationToken cancellationToken = default
    )
    {
        var container = await GetContainerAsync(containerName, cancellationToken);
        var keyField = DocumentContainers.PartitionKeyField(containerName);
        var partitionKey = document[keyField]?.Value<string>() ?? "";
        await container.UpsertItemAsync(
            document,
            new PartitionKey(partitionKey),
            cancellationToken: cancellationToken
        );
    }

    public async Task DeleteAsync(
        string containerName,
        string id,
        string? partitionKey = null,
        CancellationToken cancellationToken = default
    )
    {
        var container = await GetContainerAsync(containerName, cancellationToken);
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

    public async Task<bool> TryCreateAsync(
        string containerName,
        JObject document,
        CancellationToken cancellationToken = default
    )
    {
        var container = await GetContainerAsync(containerName, cancellationToken);
        var payload = CloneWithoutEtag(document);
        var partitionKey = new PartitionKey(
            document[DocumentContainers.PartitionKeyField(containerName)]?.Value<string>() ?? ""
        );
        try
        {
            var response = await container.CreateItemAsync(
                payload,
                partitionKey,
                cancellationToken: cancellationToken
            );
            CopyEtag(document, response.Resource);
            return true;
        }
        catch (CosmosException exception)
            when (exception.StatusCode == System.Net.HttpStatusCode.Conflict)
        {
            return false;
        }
    }

    public async Task<bool> TryReplaceAsync(
        string containerName,
        JObject document,
        string expectedEtag,
        CancellationToken cancellationToken = default
    )
    {
        if (string.IsNullOrWhiteSpace(expectedEtag))
            return false;
        var container = await GetContainerAsync(containerName, cancellationToken);
        var payload = CloneWithoutEtag(document);
        var id = document["id"]?.Value<string>() ?? "";
        var partitionKey = new PartitionKey(
            document[DocumentContainers.PartitionKeyField(containerName)]?.Value<string>() ?? ""
        );
        try
        {
            var response = await container.ReplaceItemAsync(
                payload,
                id,
                partitionKey,
                new ItemRequestOptions { IfMatchEtag = expectedEtag },
                cancellationToken
            );
            CopyEtag(document, response.Resource);
            return true;
        }
        catch (CosmosException exception)
            when (exception.StatusCode
                    is System.Net.HttpStatusCode.Conflict
                        or System.Net.HttpStatusCode.PreconditionFailed
                        or System.Net.HttpStatusCode.NotFound
            )
        {
            return false;
        }
    }

    private static JObject CloneWithoutEtag(JObject document)
    {
        var clone = (JObject)document.DeepClone();
        clone.Remove(EtagField);
        return clone;
    }

    private static void CopyEtag(JObject target, JObject source)
    {
        var etag = source[EtagField]?.DeepClone();
        if (etag is not null)
            target[EtagField] = etag;
    }

    public void Dispose() => _client?.Dispose();

    private async Task<Container> GetContainerAsync(
        string containerName,
        CancellationToken cancellationToken
    )
    {
        if (_client is null)
            throw new InvalidOperationException("Cosmos not configured");
        var partitionKeyPath = DocumentContainers.PartitionKeys.TryGetValue(
            containerName,
            out var path
        )
            ? path
            : throw new ArgumentOutOfRangeException(
                nameof(containerName),
                containerName,
                "Unknown container"
            );
        var database = await _client.CreateDatabaseIfNotExistsAsync(
            _databaseName,
            cancellationToken: cancellationToken
        );
        var response = await database.Database.CreateContainerIfNotExistsAsync(
            new ContainerProperties(containerName, partitionKeyPath),
            cancellationToken: cancellationToken
        );
        return response.Container;
    }
}
