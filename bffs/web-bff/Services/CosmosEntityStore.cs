using Azure.Core;
using Azure.Identity;
using Microsoft.Azure.Cosmos;
using Microsoft.Extensions.Configuration;
using Newtonsoft.Json.Linq;

namespace MemoryWell.WebBff.Services;

public sealed class CosmosEntityStore : IBffCosmosStore, IDisposable
{
    private const string ChronicleIdPath = "/chronicleId";
    private static readonly Dictionary<string, string> PartitionKeyPaths =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["households"] = "/id",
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
        var endpoint =
            configuration["COSMOS_ENDPOINT"] ?? configuration["CosmosDBConnection:accountEndpoint"];
        _databaseName = configuration["COSMOS_DATABASE"]
            ?? configuration["CosmosDB_name"]
            ?? "memorywell";
        if (string.IsNullOrWhiteSpace(endpoint))
            return;

        var options = new CosmosClientOptions();
        if (endpoint.Contains("localhost", StringComparison.OrdinalIgnoreCase)
            || configuration["COSMOS_DISABLE_SSL_VERIFY"] == "1")
        {
            // The Linux Cosmos emulator's direct TCP endpoints fail TLS negotiation;
            // Gateway mode keeps local emulator calls on the trusted HTTPS endpoint.
            options.ConnectionMode = ConnectionMode.Gateway;
#pragma warning disable S4830
            options.HttpClientFactory = () => new HttpClient(new HttpClientHandler
            {
                ServerCertificateCustomValidationCallback = HttpClientHandler.DangerousAcceptAnyServerCertificateValidator,
            });
#pragma warning restore S4830
        }

        var key = configuration["COSMOS_KEY"];
        if (!string.IsNullOrWhiteSpace(key))
        {
            _client = new CosmosClient(endpoint, key, options);
            return;
        }

        var clientId = configuration["CosmosDBConnection:clientId"];
        TokenCredential credential = string.IsNullOrWhiteSpace(clientId)
            ? new ManagedIdentityCredential(ManagedIdentityId.SystemAssigned)
            : new ManagedIdentityCredential(ManagedIdentityId.FromUserAssignedClientId(clientId));
        _client = new CosmosClient(endpoint, credential, options);
    }

    public bool IsConfigured => _client is not null;

    public async Task<IReadOnlyList<JObject>> ListAsync(
        string entity,
        IReadOnlyDictionary<string, string> filters,
        CancellationToken cancellationToken)
    {
        var container = await GetContainerAsync(entity, cancellationToken);
        var conditions = filters.Keys.Select(field => $"c.{field} = @{field}").ToArray();
        var query = new QueryDefinition(
            conditions.Length == 0 ? "SELECT * FROM c" : $"SELECT * FROM c WHERE {string.Join(" AND ", conditions)}");
        foreach (var filter in filters)
            query.WithParameter($"@{filter.Key}", filter.Value);

        var results = new List<JObject>();
        using var iterator = container.GetItemQueryIterator<JObject>(
            query,
            requestOptions: new QueryRequestOptions { MaxConcurrency = -1 });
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
        CancellationToken cancellationToken)
    {
        var container = await GetContainerAsync(entity, cancellationToken);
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
            catch (CosmosException)
            {
                // Match the Python BFF's cross-partition lookup fallback.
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

    public async Task UpsertAsync(
        string entity,
        JObject document,
        CancellationToken cancellationToken)
    {
        var container = await GetContainerAsync(entity, cancellationToken);
        var keyField = BffEntities.Get(entity).PartitionKeyField;
        var keyValue = keyField == "id" ? document["id"]?.Value<string>() : document[keyField]?.Value<string>();
        await container.UpsertItemAsync(
            document,
            new PartitionKey(keyValue),
            cancellationToken: cancellationToken);
    }

    public void Dispose() => _client?.Dispose();

    private async Task<Container> GetContainerAsync(string entity, CancellationToken cancellationToken)
    {
        if (_client is null)
            throw new InvalidOperationException("Cosmos not configured");
        if (!PartitionKeyPaths.TryGetValue(entity, out var partitionKeyPath))
            throw new ArgumentOutOfRangeException(nameof(entity), entity, "Unknown entity");

        var database = await _client.CreateDatabaseIfNotExistsAsync(_databaseName, cancellationToken: cancellationToken);
        var container = await database.Database.CreateContainerIfNotExistsAsync(
            new ContainerProperties(entity, partitionKeyPath),
            cancellationToken: cancellationToken);
        return container.Container;
    }
}
