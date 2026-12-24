using Azure.Core;
using Azure.Identity;
using Microsoft.Azure.Cosmos;
using Microsoft.Extensions.Configuration;

namespace MemoryWell.Core.Persistence;

public static class CosmosConfiguration
{
    public static string? Endpoint(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["COSMOS_ENDPOINT"],
            configuration["CosmosDBConnection:accountEndpoint"],
            configuration["CosmosDBConnection__accountEndpoint"]
        );

    public static string DatabaseName(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["COSMOS_DATABASE"],
            configuration["CosmosDBConnection:databaseName"],
            configuration["CosmosDB_name"],
            configuration["CosmosDBConnection__databaseName"]
        ) ?? "memorywell";

    public static string? Key(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["COSMOS_KEY"],
            configuration["CosmosDBConnection:accountKey"],
            configuration["CosmosDBConnection__accountKey"]
        );

    public static string? ClientId(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["COSMOS_CLIENT_ID"],
            configuration["CosmosDBConnection:clientId"],
            configuration["CosmosDBConnection__clientId"],
            configuration["AZURE_CLIENT_ID"]
        );

    public static bool IsConfigured(IConfiguration configuration) =>
        !string.IsNullOrWhiteSpace(Endpoint(configuration));

    public static CosmosClientOptions CreateClientOptions(IConfiguration configuration)
    {
        var options = new CosmosClientOptions();
        var endpoint = Endpoint(configuration);
        if (
            Uri.TryCreate(endpoint, UriKind.Absolute, out var endpointUri) && endpointUri.IsLoopback
        )
        {
            // The Linux Cosmos emulator's direct TCP endpoints fail TLS negotiation;
            // Gateway mode uses its HTTPS endpoint with normal certificate validation.
            options.ConnectionMode = ConnectionMode.Gateway;
        }

        return options;
    }

    public static CosmosClient? CreateClient(IConfiguration configuration)
    {
        var endpoint = Endpoint(configuration);
        if (string.IsNullOrWhiteSpace(endpoint))
            return null;

        var options = CreateClientOptions(configuration);
        var key = Key(configuration);
        if (!string.IsNullOrWhiteSpace(key))
            return new CosmosClient(endpoint, key, options);

        var clientId = ClientId(configuration);
        TokenCredential credential = string.IsNullOrWhiteSpace(clientId)
            ? new ManagedIdentityCredential(ManagedIdentityId.SystemAssigned)
            : new ManagedIdentityCredential(ManagedIdentityId.FromUserAssignedClientId(clientId));
        return new CosmosClient(endpoint, credential, options);
    }

    private static string? FirstNonEmpty(params string?[] values) =>
        values.FirstOrDefault(value => !string.IsNullOrWhiteSpace(value));
}

public static class CosmosVectorQuery
{
    public static string BuildQueryText(
        string chronicleId,
        string contributorId,
        string? householdId
    )
    {
        var conditions = new List<string>
        {
            "c.chronicleId = @chronicleId",
            "(NOT IS_DEFINED(c.isDeleted) OR c.isDeleted = false)",
            "IS_DEFINED(c.embedding)",
            "ARRAY_LENGTH(c.embedding) = 1536",
        };
        if (!string.IsNullOrWhiteSpace(contributorId))
            conditions.Add("c.contributorId = @contributorId");
        if (!string.IsNullOrWhiteSpace(householdId))
            conditions.Add("c.householdId = @householdId");
        return "SELECT TOP @topK * FROM c WHERE "
            + string.Join(" AND ", conditions)
            + " ORDER BY VectorDistance(c.embedding, @embedding)";
    }

    public static QueryDefinition Build(
        string chronicleId,
        string contributorId,
        string? householdId,
        IReadOnlyList<float> embedding,
        int topK
    )
    {
        var query = new QueryDefinition(BuildQueryText(chronicleId, contributorId, householdId))
            .WithParameter("@chronicleId", chronicleId)
            .WithParameter("@embedding", embedding.ToArray())
            .WithParameter("@topK", topK);
        if (!string.IsNullOrWhiteSpace(contributorId))
            query.WithParameter("@contributorId", contributorId);
        if (!string.IsNullOrWhiteSpace(householdId))
            query.WithParameter("@householdId", householdId);
        return query;
    }
}

public sealed class CosmosMemoryStore : IMemoryStore, IVectorMemoryStore, IDisposable
{
    private const string ContainerName = "memories";
    private readonly CosmosClient? _client;
    private readonly string _databaseName;

    public CosmosMemoryStore(IConfiguration configuration)
    {
        _client = CosmosConfiguration.CreateClient(configuration);
        _databaseName = CosmosConfiguration.DatabaseName(configuration);
    }

    public bool IsConfigured => _client is not null;

    public async Task<MemoryDocument> UpsertAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default
    )
    {
        var container = await GetContainerAsync(cancellationToken);
        var response = await container.UpsertItemAsync(
            memory,
            new PartitionKey(memory.ChronicleId),
            cancellationToken: cancellationToken
        );
        return response.Resource;
    }

    public async Task<MemoryDocument?> GetAsync(
        string id,
        string? chronicleId,
        CancellationToken cancellationToken = default
    )
    {
        var container = await GetContainerAsync(cancellationToken);
        if (!string.IsNullOrWhiteSpace(chronicleId))
        {
            try
            {
                var response = await container.ReadItemAsync<MemoryDocument>(
                    id,
                    new PartitionKey(chronicleId),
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
        using var iterator = container.GetItemQueryIterator<MemoryDocument>(query);
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            var first = page.FirstOrDefault();
            if (first is not null)
                return first;
        }

        return null;
    }

    public async Task<IReadOnlyList<MemoryDocument>> ListAsync(
        string chronicleId,
        CancellationToken cancellationToken = default
    )
    {
        var container = await GetContainerAsync(cancellationToken);
        var query = new QueryDefinition(
            "SELECT * FROM c WHERE c.chronicleId = @chronicleId AND (NOT IS_DEFINED(c.isDeleted) OR c.isDeleted = false)"
        ).WithParameter("@chronicleId", chronicleId);
        var results = new List<MemoryDocument>();
        using var iterator = container.GetItemQueryIterator<MemoryDocument>(
            query,
            requestOptions: new QueryRequestOptions { PartitionKey = new PartitionKey(chronicleId) }
        );
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            results.AddRange(page);
        }

        return results;
    }

    public async Task<IReadOnlyList<MemoryDocument>> SearchAsync(
        string chronicleId,
        string contributorId,
        string? householdId,
        IReadOnlyList<float> embedding,
        int topK = 5,
        CancellationToken cancellationToken = default
    )
    {
        if (string.IsNullOrWhiteSpace(chronicleId))
            throw new ArgumentException(
                "Chronicle id is required for scoped vector search.",
                nameof(chronicleId)
            );
        if (embedding.Count != Agents.EmbeddingDimensions.Size)
            throw new ArgumentException(
                $"Embedding must contain {Agents.EmbeddingDimensions.Size} dimensions.",
                nameof(embedding)
            );
        var limit = topK > 0 ? topK : 5;
        var container = await GetContainerAsync(cancellationToken);
        var query = CosmosVectorQuery.Build(
            chronicleId,
            contributorId,
            householdId,
            embedding,
            limit
        );
        var results = new List<MemoryDocument>();
        using var iterator = container.GetItemQueryIterator<MemoryDocument>(
            query,
            requestOptions: new QueryRequestOptions
            {
                PartitionKey = new PartitionKey(chronicleId),
                MaxItemCount = limit,
            }
        );
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            results.AddRange(page);
            if (results.Count >= limit)
                break;
        }

        return results.Take(limit).ToArray();
    }

    public void Dispose() => _client?.Dispose();

    private async Task<Container> GetContainerAsync(CancellationToken cancellationToken)
    {
        if (_client is null)
            throw new InvalidOperationException("Cosmos not configured");
        var database = await _client.CreateDatabaseIfNotExistsAsync(
            _databaseName,
            cancellationToken: cancellationToken
        );
        var response = await database.Database.CreateContainerIfNotExistsAsync(
            new ContainerProperties(ContainerName, "/chronicleId"),
            cancellationToken: cancellationToken
        );
        return response.Container;
    }
}
